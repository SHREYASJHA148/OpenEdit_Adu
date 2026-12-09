import subprocess


def ff(*args, cwd):
    return subprocess.run(
        ["ffmpeg", "-v", "error", "-nostdin", "-n", "-filter_threads", "1", *map(str, args)],
        cwd=cwd,
        capture_output=True,
        check=True,
        timeout=45,
    ).stdout
