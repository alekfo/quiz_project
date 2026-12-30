"""Фиксированная диагностика dev. Вывод — только проверенные показатели JSON."""

import json
import re
import shlex
import subprocess
import sys


# Команда передаётся по SSH без создания файла на сервере. Ни одного аргумента
# от агента. В частности, не исполняем Compose-конфигурацию из рабочей копии.
REMOTE = r"""
import json, os, re, shutil, subprocess, time

def read(*argv, timeout=3):
    try:
        p = subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                           stderr=subprocess.DEVNULL, timeout=timeout, check=True)
        return p.stdout.decode('utf-8', 'replace').strip()
    except (OSError, subprocess.SubprocessError):
        return None

def cpu():
    with open('/proc/stat') as f:
        ticks = list(map(int, f.readline().split()[1:9]))
    return sum(ticks), sum(ticks[3:5])

result = {'protocol': 1}
start, idle = cpu()
with open('/proc/uptime') as f:
    result['uptime_seconds'] = int(float(f.read().split()[0]))
with open('/proc/meminfo') as f:
    for line in f:
        key, value = line.split(':', 1)
        if key in ('MemTotal', 'MemAvailable'):
            result['ram_total_mib' if key == 'MemTotal' else 'ram_available_mib'] = int(value.split()[0]) // 1024
disk = shutil.disk_usage('/')
result['disk_free_mib'] = disk.free // 2**20
result['disk_total_mib'] = disk.total // 2**20
time.sleep(1)
end, new_idle = cpu()
if end > start:
    result['cpu_percent'] = round(100 * (1 - (new_idle - idle) / (end - start)), 2)

# HEAD каталога на сервере сам по себе не доказывает версию образа.
result['git_sha'] = read('git', '-C', '/home/alek_fo/quiz_project', 'rev-parse', '--verify', 'HEAD')
names = {'web': 'quiz-web', 'nginx': 'quiz-nginx',
         'db': 'quiz_project-quiz-db-1', 'redis': 'quiz_project-quiz-redis-1'}
containers = {}
rows = read('docker', 'ps', '-a', '--format', '{{.Names}} {{.State}}')
if rows is not None:
    states = dict(row.split() for row in rows.splitlines() if len(row.split()) == 2)
    for key, name in names.items():
        containers[key] = {'state': states.get(name, 'missing')}
    running = [name for name in names.values() if states.get(name) == 'running']
    if running:
        stats = read('docker', 'stats', '--no-stream', '--format',
                     '{{.Name}} {{.CPUPerc}} {{.MemPerc}}', *running, timeout=6)
        for line in (stats or '').splitlines():
            fields = line.split()
            if len(fields) == 3 and fields[0] in running:
                key = next(k for k, v in names.items() if v == fields[0])
                for field, raw in zip(('cpu_percent', 'ram_percent'), fields[1:]):
                    if re.fullmatch(r'[0-9]+(?:\.[0-9]+)?%', raw):
                        containers[key][field] = float(raw[:-1])
    result['containers'] = containers

def check(key, *args, expected=None):
    output = read('docker', 'exec', names[key], *args)
    return output is not None and (expected is None or output == expected)

if containers:
    result['postgres'] = check('db', 'sh', '-c', 'pg_isready -q -t 2 -U "$POSTGRES_USER" -d "$POSTGRES_DB"')
    result['redis'] = check('redis', 'redis-cli', 'ping', expected='PONG')
    result['nginx'] = check('nginx', 'nginx', '-t')
    result['web_health'] = read('docker', 'inspect', '--format', '{{.State.Health.Status}}', names['web'])
    # Только агрегаты ограниченной выборки. Не передавать строки журнала клиенту.
    logs = read('docker', 'logs', '--since', '15m', '--tail', '2000', names['nginx'])
    if logs is not None:
        codes = re.findall(r'(?m)^\S+ \[[^\]\n]+\] host=quizcrowd\.online method=\S+ status=(\d{3}) ', logs)
        result['http_sample'] = len(codes)
        result['http_5xx'] = sum(code.startswith('5') for code in codes)
        result['upgrades_101'] = codes.count('101')

# TLS и HTTP через nginx на loopback, без внешнего DNS, редиректов и cookie.
code = read('curl', '-q', '--noproxy', '*', '--resolve', 'quizcrowd.online:443:127.0.0.1',
            '--max-time', '5', '-s', '-o', '/dev/null', '-w', '%{http_code}',
            'https://quizcrowd.online/', timeout=6)
result['https_code'] = int(code) if code and code.isdigit() else 0
print(json.dumps(result, allow_nan=False))
"""


def ssh_command():
    return [
        "ssh", "-n", "-T", "-a", "-x", "-S", "none",
        "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
        "-o", "ConnectTimeout=7", "-o", "ConnectionAttempts=1",
        "-o", "ClearAllForwardings=yes", "-o", "PermitLocalCommand=no",
        "-o", "UpdateHostKeys=no", "-o", "RemoteCommand=none",
        "prepstats", shlex.join(["/usr/bin/python3", "-I", "-B", "-c", REMOTE]),
    ]


def sanitize(raw: bytes):
    """Запрещаем перенос произвольных полей, диагностических строк и логов."""
    if len(raw) > 16384:
        raise ValueError("oversized")
    data = json.loads(raw)
    if not isinstance(data, dict) or type(data.get("protocol")) is not int or data["protocol"] != 1:
        raise ValueError("protocol")
    metrics = {}
    sha = data.get("git_sha")
    if isinstance(sha, str) and re.fullmatch(r"[a-f0-9]{40}", sha):
        metrics["git_sha"] = sha
    for key in ("postgres", "redis", "nginx"):
        if type(data.get(key)) is bool:
            metrics[key] = data[key]
    for key in ("uptime_seconds", "ram_total_mib", "ram_available_mib",
                "disk_free_mib", "disk_total_mib", "http_sample", "http_5xx", "upgrades_101"):
        value = data.get(key)
        if type(value) is int and 0 <= value <= 2**48:
            metrics[key] = value
    value = data.get("cpu_percent")
    if type(value) in (float, int) and 0 <= value <= 100:
        metrics["cpu_percent"] = value
    code = data.get("https_code")
    if type(code) is int and (code == 0 or 100 <= code <= 599):
        metrics["https_code"] = code
    if data.get("web_health") in ("starting", "healthy", "unhealthy"):
        metrics["web_health"] = data["web_health"]
    containers = data.get("containers")
    if isinstance(containers, dict):
        for key in ("web", "db", "nginx", "redis"):
            item = containers.get(key)
            if not isinstance(item, dict) or item.get("state") not in (
                "running", "missing", "paused", "created", "restarting", "exited", "dead", "removing"
            ):
                continue
            clean = {"state": item["state"]}
            for name, limit in (("cpu_percent", 100000), ("ram_percent", 100)):
                value = item.get(name)
                if type(value) in (float, int) and 0 <= value <= limit:
                    clean[name] = value
            metrics.setdefault("containers", {})[key] = clean
    if not metrics:
        raise ValueError("empty")
    return metrics


def probe():
    try:
        result = subprocess.run(ssh_command(), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, timeout=45, check=False)
    except subprocess.TimeoutExpired:
        return {"status": "timeout"}
    except OSError:
        return {"status": "ssh_error"}
    if result.returncode:
        return {"status": "ssh_error" if result.returncode == 255 else "probe_error"}
    try:
        metrics = sanitize(result.stdout)
    except (ValueError, RecursionError):
        return {"status": "invalid_response"}
    failed = (
        any(metrics.get(k) is False for k in ("postgres", "redis", "nginx"))
        or any(c["state"] != "running" for c in metrics.get("containers", {}).values())
        or metrics.get("web_health") == "unhealthy"
        or ("https_code" in metrics and metrics["https_code"] not in (200, 302))
    )
    # Даже при успехе локальных проверок не подтверждены внешний WS и свежесть копии.
    return {"status": "service_error" if failed else "partial", "metrics": metrics}


def main():
    if sys.argv[1:]:
        return 2
    report = probe()
    print(json.dumps(report, allow_nan=False))
    return 0 if report["status"] == "partial" else 1


if __name__ == "__main__":
    sys.exit(main())
