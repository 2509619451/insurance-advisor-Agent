"""Run from the project root on Windows. Only MinerU result downloads use Schannel."""
import base64
import re
import subprocess
import sys


def main():
    cmd = ["docker", "compose", "exec", "-T", "-e", "MINERU_WINDOWS_DOWNLOAD=1",
           "backend", "python", "scripts/ingest_rag.py", *sys.argv[1:]]
    with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        for line in proc.stdout:
            if not line.startswith(b"MINERU_DOWNLOAD "):
                print(line.decode("utf-8", errors="replace").rstrip(), flush=True)
                continue
            url = line.split(b" ", 1)[1].strip()
            if not re.fullmatch(rb'https://cdn-mineru\.openxlab\.org\.cn/[^"\\\s]+', url):
                proc.stdin.close()
                raise ValueError("Unexpected MinerU download URL")
            # Use stdin so the signed URL stays out of command lines and logs.
            result = subprocess.run(
                ["curl.exe", "-q", "-fsS", "--max-time", "300", "--retry", "2", "-K", "-"],
                input=b'url = "' + url + b'"\n', stdout=subprocess.PIPE,
            )
            data = result.stdout if result.returncode == 0 else b""
            proc.stdin.write(base64.b64encode(data) + b"\n")
            proc.stdin.flush()
        return proc.wait()


if __name__ == "__main__":
    sys.exit(main())
