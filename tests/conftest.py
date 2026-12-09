import pytest
from media_fixtures import ff


@pytest.fixture(scope="module")
def media(tmp_path_factory):
    d = tmp_path_factory.mktemp("media")
    ff(
        "-f",
        "lavfi",
        "-i",
        "nullsrc=s=160x96:r=10:d=2,geq=lum='24+8*N':cb=128:cr=128",
        "-f",
        "lavfi",
        "-i",
        "sine=f=440:r=44100:d=2",
        "-c:v",
        "ffv1",
        "-c:a",
        "pcm_s16le",
        "counter.mkv",
        cwd=d,
    )
    ff(
        "-i",
        "counter.mkv",
        "-an",
        "-vf",
        "select='not(eq(n,2)+eq(n,3))'",
        "-fps_mode",
        "vfr",
        "-c:v",
        "ffv1",
        "vfr.mkv",
        cwd=d,
    )
    ff(
        "-f",
        "lavfi",
        "-i",
        "nullsrc=s=65x49:r=10:d=0.1,format=yuv444p",
        "-c:v",
        "ffv1",
        "odd.mkv",
        cwd=d,
    )
    ff(
        "-f",
        "lavfi",
        "-i",
        "color=red:s=64x48:r=10:d=0.1,format=yuv420p10le",
        "-c:v",
        "ffv1",
        "hdr.mkv",
        cwd=d,
    )
    return d
