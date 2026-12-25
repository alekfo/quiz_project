"""Фиксированные операции QuizCrowd. Согласие читает только owner_decision.py."""
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
STATE = ROOT / ".codex-local" / "approvals"
REPO = "alekfo/quiz_project"
STAGES = ("publish", "pr", "merge")
TTL = 1800


def require(ok, message="Операция запрещена"):
    if not ok:
        raise RuntimeError(message)


def safe_branch(name):
    return isinstance(name, str) and bool(re.fullmatch(
        r"(feature|fix|perf|infra)/[A-Za-z0-9][A-Za-z0-9_-]{0,99}", name))


def allowed_command(command):
    match = re.fullmatch(r"python3? -I \.codex/hooks/release\.py (.+)", command)
    if not match:
        return False
    action = match[1]
    if action.startswith(("start ", "switch ")):
        return safe_branch(action.split(" ", 1)[1])
    return bool(re.fullmatch(
        r"status|fetch|prepare (publish|pr|merge) [0-9]+|execute [0-9a-f]{32}|cleanup [1-9][0-9]*", action))


def merge_ready(pr, backup):
    checks = pr.get("statusCheckRollup") or []
    return (pr.get("baseRefName") == "release" and safe_branch(pr.get("headRefName"))
            and bool(re.fullmatch("[0-9a-f]{40}", pr.get("headRefOid") or ""))
            and pr.get("mergeStateStatus") == "CLEAN" and pr.get("state") == "OPEN"
            and pr.get("isDraft") is False
            and (pr.get("reviewDecision") == "APPROVED" or (
                pr.get("reviewDecision") in ("", None) and pr.get("requiredReviews") == 0))
            and all(any(c.get("name") == name and c.get("status") == "COMPLETED"
                        and c.get("conclusion") == "SUCCESS" for c in checks)
                    for name in set(pr.get("requiredChecks", [])) | {"test"})
            and all((c.get("status"), c.get("conclusion")) == ("COMPLETED", "SUCCESS")
                    or (c.get("name") == "deploy-dev" and c.get("status") == "COMPLETED"
                        and c.get("conclusion") == "SKIPPED" and "deploy-dev" not in pr.get("requiredChecks", []))
                    or (c.get("context") and c.get("state") == "SUCCESS") for c in checks)
            and isinstance(pr.get("migrations"), list)
            and (not pr["migrations"] or backup is True))


def run(*args):
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GH_PROMPT_DISABLED="1",
               GH_HOST="github.com", GH_NO_UPDATE_NOTIFIER="1", GIT_LITERAL_PATHSPECS="1")
    result = subprocess.run(args, cwd=ROOT, env=env, stdin=subprocess.DEVNULL,
                            capture_output=True, timeout=90)
    require(result.returncode == 0, "Ошибка Git или GitHub. Сверьте результат до повтора.")
    return result.stdout.decode("utf-8").rstrip("\n")


def git(*args):
    return run("git", *args)


def api(path, *args):
    return json.loads(run("gh", "api", "--hostname", "github.com", "repos/" + REPO + path, *args))


def origin():
    for flags in ([], ["--push"]):
        url = git("remote", "get-url", "--all", *flags, "origin")
        require(url in ("https://github.com/" + REPO, "https://github.com/" + REPO + ".git",
                        "git@github.com:" + REPO + ".git"), "Неверный origin")


def remote_sha(branch):
    ref = "refs/heads/" + branch
    row = git("ls-remote", "--refs", "origin", ref)
    if not row:
        return None
    sha, actual = row.split()
    require(actual == ref and re.fullmatch("[0-9a-f]{40}", sha))
    return sha


def tracked_state():
    require(not git("ls-tree", "-r", "--name-only", "HEAD", "--", ".codex-local", "infrastructure_reports"))
    require(not git("diff", "--cached", "--name-only"), "Индекс уже содержит изменения")
    for marker in ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply"):
        require(not (ROOT / git("rev-parse", "--git-path", marker)).exists(), "Не завершена операция Git")
    return git("branch", "--show-current"), git("rev-parse", "--verify", "HEAD")


def manifest(paths):
    require(isinstance(paths, list) and paths and len(set(paths)) == len(paths))
    actual = set(git("diff", "--name-only", "--no-renames", "-z", "HEAD").split("\0"))
    actual.update(git("ls-files", "-o", "--exclude-standard", "-z").split("\0"))
    actual.discard("")
    require(set(paths) == actual, "Список изменений не совпадает с заданием")
    result = {}
    for name in sorted(paths):
        path = ROOT / name
        require(name and path.is_relative_to(ROOT) and not Path(name).is_absolute()
                and ".." not in Path(name).parts and path.resolve() == path
                and all(part.casefold() not in (".git", ".codex-local", ".ssh", "infrastructure_reports")
                        and not part.casefold().startswith(".env") for part in Path(name).parts)
                and path.name.casefold() not in {"dev_server.md", "id_rsa", "id_ed25519"}
                and path.suffix.lower() not in (".key", ".pem", ".sqlite3")
                and name.isprintable(), "Недопустимый путь")
        if not path.exists():
            result[name] = None
        else:
            require(path.is_file() and path.stat().st_nlink == 1)
            result[name] = [git("hash-object", "--", name), bool(path.stat().st_mode & 0o111)]
    return result


def pr_info(number):
    require(type(number) is int and number > 0)
    fields = ("number,baseRefName,headRefName,headRefOid,mergeStateStatus,state,isDraft,"
              "reviewDecision,statusCheckRollup,isCrossRepository,mergeCommit")
    info = json.loads(run("gh", "pr", "view", str(number), "--repo", REPO, "--json", fields))
    require(info["number"] == number and info["isCrossRepository"] is False
            and info["baseRefName"] == "release" and safe_branch(info["headRefName"]))
    return info


def read_record(path):
    require(path.resolve() == path and path.is_file() and path.stat().st_nlink == 1
            and path.stat().st_size <= 2**20)
    value = json.loads(path.read_text(encoding="utf-8"))
    require(isinstance(value, dict))
    return value


def snapshot(stage, task):
    require(stage in STAGES and re.fullmatch("[0-9]+", task))
    origin()
    branch, head = tracked_state()
    require(safe_branch(branch), "Нужна рабочая ветка задачи")
    spec = read_record(ROOT / ".codex-local" / "tasks" / task / "release.json")
    require(spec["branch"] == branch and isinstance(spec["plan"], str) and spec["plan"].strip())
    base = remote_sha("release")
    require(base and git("merge-base", head, base) == base, "Сначала актуализируйте базу release")
    remote = remote_sha(branch)
    data = dict(repo=REPO, target="release", branch=branch, head=head, base=base,
                remote=remote, plan=spec["plan"], task=task)
    if stage == "publish":
        require((remote is None and head == base) or remote == head, "Есть несогласованные коммиты")
        message = spec["message"]
        require(isinstance(message, str) and message.strip() and message.isprintable())
        return dict(data, files=manifest(spec["files"]), message=message)
    require(head == remote and head != base and not git("status", "--porcelain"),
            "Нужна чистая опубликованная рабочая ветка")
    files = git("diff", "--no-renames", "--name-only", "-z", base, head).split("\0")
    data["migrations"] = sorted(n for n in files if "migrations" in Path(n).parts and n.endswith(".py"))
    if stage == "pr":
        title, body = spec["title"], spec["body"]
        require(isinstance(title, str) and title.strip() and title.isprintable() and isinstance(body, str))
        require(not api("/pulls?state=open&head=alekfo:" + branch), "PR уже открыт")
        return dict(data, title=title, body=body)
    pr = pr_info(spec["pr"])
    require(pr["headRefOid"] == head and pr["headRefName"] == branch)
    protection = api("/branches/release/protection")
    rules = protection["required_status_checks"]
    require(rules["strict"] is True and "test" in rules["contexts"])
    pr["requiredReviews"] = protection["required_pull_request_reviews"]["required_approving_review_count"]
    pr["requiredChecks"] = rules["contexts"]
    pr["migrations"] = data["migrations"]
    backup = spec.get("backup") if data["migrations"] else None
    require(merge_ready(pr, isinstance(backup, str) and bool(backup.strip())),
            "Нет успешного CI, одобрений, совместимости или сведений о копии")
    return dict(data, pr=pr["number"], backup=backup, reviews=pr["requiredReviews"],
                checks=sorted(c.get("name") or c.get("context") for c in pr["statusCheckRollup"]))


def perform(stage, data):
    branch, head = data["branch"], data["head"]
    require(safe_branch(branch) and data["target"] == "release" and data["repo"] == REPO)
    if stage == "publish":
        files = data["files"]
        git("add", "--", *files)
        staged = git("diff", "--cached", "--no-renames", "--name-only", "-z").split("\0")
        require(set(filter(None, staged)) == set(files), "Индекс изменился")
        for path, expected in files.items():
            entry = git("ls-files", "-s", "--", path)
            if expected is None:
                require(not entry)
            else:
                mode, oid, number = entry.split("\t")[0].split()
                require(number == "0" and oid == expected[0]
                        and mode == ("100755" if expected[1] else "100644"))
        require(git("branch", "--show-current") == branch and git("rev-parse", "HEAD") == head)
        tree = git("write-tree")
        require(git("diff", "--cached", "--no-renames", "--name-only", "-z") == "\0".join(files) + "\0",
                "Индекс изменился во время проверки")
        for path, expected in files.items():
            entry = git("ls-files", "-s", "--", path)
            if expected is None:
                require(not entry)
            else:
                mode, oid, number = entry.split("\t")[0].split()
                require(number == "0" and oid == expected[0]
                        and mode == ("100755" if expected[1] else "100644"))
        require(git("write-tree") == tree, "Дерево индекса изменилось")
        git("commit", "-m", data["message"])
        commit = git("rev-parse", "HEAD")
        require(git("rev-parse", "HEAD^{tree}") == tree and git("rev-parse", "HEAD^") == head)
        require(remote_sha(branch) == data["remote"] and remote_sha("release") == data["base"])
        git("push", "origin", commit + ":refs/heads/" + branch)
        require(remote_sha(branch) == commit)
        return {"commit": commit}
    if stage == "pr":
        created = api("/pulls", "-X", "POST", "-f", "base=release", "-f", "head=" + branch,
                      "-f", "title=" + data["title"], "-f", "body=" + data["body"])
        require(created["head"]["sha"] == head and created["base"]["sha"] == data["base"],
                "PR создан, но SHA изменился. Остановить выпуск.")
        return {"pr": created["number"]}
    require(stage == "merge")
    require(snapshot("merge", data["task"]) == data, "PR изменился перед слиянием")
    merged = api("/pulls/%d/merge" % data["pr"], "-X", "PUT", "-f", "sha=" + head,
                 "-f", "merge_method=merge")
    require(merged.get("merged") is True)
    return {"merge": merged["sha"]}


def digest(record):
    raw = json.dumps(record, sort_keys=True, ensure_ascii=False).encode()
    return hashlib.sha256(raw).hexdigest()


def write_once(path, record):
    try:
        with path.open("x", encoding="utf-8") as file:
            json.dump(record, file, ensure_ascii=False)
    except FileExistsError:
        raise RuntimeError("Решение уже записано или использовано") from None


def request_dir(uid):
    require(re.fullmatch("[0-9a-f]{32}", uid))
    directory = STATE / uid
    require(directory.resolve() == directory)
    return directory


def prepare(stage, task):
    require(stage in STAGES and re.fullmatch("[0-9]+", task))
    record = dict(id=secrets.token_hex(16), stage=stage, task=task,
                  snapshot=snapshot(stage, task), created=time.time())
    directory = request_dir(record["id"])
    directory.mkdir(mode=0o700, parents=True)
    write_once(directory / "request.json", record)
    return record


def pending(uid):
    directory = request_dir(uid)
    record = read_record(directory / "request.json")
    require(record["id"] == uid and record["stage"] in STAGES)
    require(0 <= time.time() - record["created"] <= TTL, "Запрос просрочен")
    require(not (directory / "claimed.json").exists(), "Запрос закрыт")
    return record


def approve(uid, decision):
    record = pending(uid)
    require(decision in ("approve", "cancel"))
    file = "approval.json" if decision == "approve" else "claimed.json"
    write_once(request_dir(uid) / file, dict(decision=decision, at=time.time(), digest=digest(record)))


def execute(uid):
    record = pending(uid)
    directory = request_dir(uid)
    proof = directory / "approval.json"
    require(proof.is_file(), "Нет подтверждения владельца")
    approval = read_record(proof)
    require(approval["decision"] == "approve" and approval["digest"] == digest(record))
    # Атомарно закрываем запрос до внешнего вызова, даже если его исход будет неизвестен.
    write_once(directory / "claimed.json", dict(decision="execute", at=time.time()))
    stage = record["stage"]
    current = snapshot(stage, record["task"])
    require(current == record["snapshot"] and time.time() - record["created"] <= TTL,
            "Согласованная версия изменилась, требуется новый запрос")
    result = perform(stage, current)
    if isinstance(result, dict):
        write_once(directory / "result.json", result)
    return result


def cleanup(number):
    pr = pr_info(number)
    require(pr["state"] == "MERGED" and pr["mergeCommit"])
    sha = pr["mergeCommit"]["oid"]
    report = read_record(ROOT / "infrastructure_reports" / "last_check.json")
    require(report.get("deployed_sha") == sha and report.get("outcome") == "ok"
            and all(report.get(k) is True for k in ("http", "websocket", "logs")))
    name, tip = pr["headRefName"], pr["headRefOid"]
    require(not git("status", "--porcelain") and git("branch", "--show-current") == "release")
    require(sha == remote_sha("release") == git("rev-parse", "HEAD"))
    require(git("rev-parse", "refs/heads/" + name) == tip and remote_sha(name) in (None, tip))
    git("merge-base", "--is-ancestor", tip, sha)
    git("branch", "-d", "--", name)
    return {"local_branch_removed": name}


def main(args):
    require(allowed_command("python3 -I .codex/hooks/release.py " + " ".join(args))
            and all(not re.search(r"\s", arg) for arg in args))
    require(Path.cwd().resolve() == ROOT)
    origin()
    action = args[0]
    if action == "prepare":
        return prepare(*args[1:])
    if action == "execute":
        return execute(args[1])
    if action == "cleanup":
        return cleanup(int(args[1]))
    if action == "status":
        info = api("/branches/release")
        return {"protected": info["protected"], "release": info["commit"]["sha"],
                "push": api("")["permissions"]["push"]}
    if action == "fetch":
        git("fetch", "--no-tags", "origin", "refs/heads/release:refs/remotes/origin/release")
        return {"release": git("rev-parse", "refs/remotes/origin/release")}
    branch, head = tracked_state()
    require(not git("status", "--porcelain") and (branch == "release" or safe_branch(branch)))
    target = args[1]
    require(safe_branch(target))
    if action == "start":
        require(branch == "release" and head == remote_sha("release") and remote_sha(target) is None)
        git("switch", "--no-overwrite-ignore", "-c", target)
    else:
        require(action == "switch")
        ref = "refs/heads/" + target
        git("rev-parse", "--verify", ref)
        require(not git("ls-tree", "-r", "--name-only", ref, "--", ".codex-local", "infrastructure_reports"))
        require(not git("diff", "--name-only", head, ref, "--", ".codex", ".agents", "AGENTS.md"))
        git("switch", "--no-overwrite-ignore", "--no-guess", target)
    return {"branch": git("branch", "--show-current")}


if __name__ == "__main__":
    try:
        print(json.dumps(main(sys.argv[1:]), ensure_ascii=False))
    except RuntimeError as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)
    except Exception:
        print("Операция остановлена. Сверьте локальное состояние и GitHub до повтора.", file=sys.stderr)
        sys.exit(1)
