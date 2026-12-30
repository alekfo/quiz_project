"""Выдача наград из снимка очереди на момент открытия главного меню."""
from datetime import timedelta
from uuid import uuid4

from django.core import signing
from django.db import transaction
from django.db.models import Q
from django.http import Http404
from django.urls import reverse
from django.utils import timezone

from .models import Notification


SALT = "quiz_statistics.award_queue"
LEASE = timedelta(seconds=15)


def pending_queue(user):
    ids = list(Notification.objects.filter(recipient=user, delivered_at=None)
               .order_by("created_at", "pk").values_list("pk", flat=True))
    return signing.dumps([user.pk, ids], salt=SALT, compress=True) if ids else None


def unpack(user, token):
    try:
        owner, ids = signing.loads(token, salt=SALT)
    except signing.BadSignature:
        raise Http404 from None
    if owner != user.pk:
        raise Http404
    return ids


def _result(user, status, added=0):
    unread = Notification.objects.delivered_to(user).filter(read_at=None).count()
    return {"status": status, "added": added, "unread": unread}


@transaction.atomic
def claim(user, ids):
    pending = Notification.objects.filter(recipient=user, delivered_at=None, pk__in=ids)
    notice = pending.select_for_update().order_by("created_at", "pk").first()
    if not notice:
        return _result(user, "done")

    now = timezone.now()
    if notice.claim_until and notice.claim_until > now:
        return {"status": "busy", "retry_ms": int((notice.claim_until - now).total_seconds()*1000) + 100}

    attempt = uuid4()
    updated = pending.filter(pk=notice.pk).filter(
        Q(claim_until=None) | Q(claim_until__lte=now)
    ).update(claim_id=attempt, claim_until=now + LEASE)
    if not updated:
        return {"status": "busy", "retry_ms": 1000}

    award = notice.award
    return {
        "status": "claimed", "claim": str(attempt), "lease_ms": int(LEASE.total_seconds()*1000),
        "confirm_url": reverse("quiz_statistics:award_confirm", args=[notice.pk]),
        "position": ids.index(notice.pk) + 1, "total": len(ids),
        "kind": award.kind, "level": award.threshold,
        "title": award.series_identity.title if award.series_identity_id else "",
    }


@transaction.atomic
def confirm(user, ids, pk, attempt, skip_all):
    if pk not in ids:
        raise Http404
    # При массовом пропуске сначала блокируем все строки по PK, без JOIN по nullable FK.
    owned = Notification.objects.filter(recipient=user, pk__in=ids if skip_all else [pk])
    locked = {n.pk: n for n in owned.select_for_update().order_by("pk")}
    current = locked.get(pk)
    if not current:
        raise Http404
    if current.delivered_at:
        return _result(user, "delivered")
    now = timezone.now()
    if (not current.claim_id or str(current.claim_id) != attempt
            or not current.claim_until or current.claim_until <= now):
        return _result(user, "expired")

    targets = owned.filter(delivered_at=None).filter(
        Q(pk=pk, claim_id=current.claim_id) | Q(claim_until=None) | Q(claim_until__lte=now)
    )
    added = targets.update(delivered_at=now, claim_id=None, claim_until=None)
    return _result(user, "delivered", added)
