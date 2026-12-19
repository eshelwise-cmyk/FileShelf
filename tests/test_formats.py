"""Real conversions: every target for one sample of each kind, outside the real shelf."""
import subprocess, sys, tempfile, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import converters as c

missing = c.missing_tools()
if missing:
    sys.exit("missing: " + ", ".join(t.name for t in missing))

tmp = Path(tempfile.mkdtemp(prefix="fs-test-"))
src = tmp / "src dir"; src.mkdir()
ff, im = c.find_tool("ffmpeg"), c.find_tool("magick")
name = "sämple file"


def run(*a):
    subprocess.run([str(x) for x in a], check=True, capture_output=True)


run(im, "-size", "301x201", "gradient:red-blue", src / f"{name}.png")
run(ff, "-y", "-f", "lavfi", "-i", "testsrc=s=321x241:d=1", "-f", "lavfi", "-i", "sine=d=1",
    "-pix_fmt", "yuv444p", src / f"{name}.mkv")
run(ff, "-y", "-f", "lavfi", "-i", "testsrc=s=321x241:d=1", "-pix_fmt", "yuv444p", src / "silent.mkv")
run(ff, "-y", "-f", "lavfi", "-i", "sine=d=1", src / f"{name}.wav")
run(ff, "-y", "-f", "lavfi", "-i", "testsrc=s=101x101:d=1:r=5", src / f"{name}.gif")
(src / f"{name}.md").write_text("# Héllo\n\nSome *text*.\n\n- one\n- two\n", encoding="utf-8")
(src / f"{name}.csv").write_text("a,b\n1,é\n", encoding="utf-8")
(src / f"{name}.svg").write_text(
    '<svg xmlns="http://www.w3.org/2000/svg" width="50" height="50"><circle cx="25" cy="25" r="20" fill="red"/></svg>')
c.convert(src / f"{name}.md", "docx", src)
c.convert(src / f"{name}.csv", "xlsx", src)
# A presentation, made by pandoc because no sample is at hand.
run(c.find_tool("pandoc"), src / f"{name}.md", "-o", src / f"{name}.pptx")

MAGIC = {"pdf": b"%PDF", "png": b"\x89PNG", "docx": b"PK", "xlsx": b"PK", "odt": b"PK", "ods": b"PK",
         "pptx": b"PK", "odp": b"PK", "epub": b"PK", "gif": b"GIF8", "jpg": b"\xff\xd8", "webp": b"RIFF",
         "bmp": b"BM", "ico": b"\0\0\1\0", "rtf": b"{\\rtf", "flac": b"fLaC", "ogg": b"OggS", "wav": b"RIFF"}


def one(job):
    f, t = job
    out = Path(tempfile.mkdtemp(dir=tmp))
    start = time.time()
    try:
        res = c.convert(f, t, out)
        main = [p for p in res if p.is_dir() or p.suffix == "." + c.media.EDIT_FORMATS.get(t, ("", t))[1]]
        if not main or main[0].stat().st_size == 0:
            return False, f, t, f"bad output {[p.name for p in res]}"
        if main[0].is_dir():
            return any(p.suffix == f".{t}" for p in main[0].iterdir()), f, t, main[0].name
        if t in MAGIC and not main[0].read_bytes().startswith(MAGIC[t]):
            return False, f, t, "wrong file contents"
        if f.suffix in (".mkv", ".wav") or t in ("mp4", "webm"):
            run(ff, "-v", "error", "-i", main[0], "-f", "null", "-")
        extra = f" ({len(res)} files)" if len(res) > 1 else ""
        return True, f, t, f"{time.time() - start:.1f}s{extra}"
    except Exception as e:
        if f.stem == 'silent' and str(e) == 'This video has no sound to extract.':
            return True, f, t, 'clear no-sound message'
        return False, f, t, str(e)


for t in ('pdf', 'odt', 'pdf'):
    print('alone, docx ->', t, one((src / f'{name}.docx', t))[3])
jobs = [(f, t) for f in sorted(src.iterdir()) for t in c.targets_for(f)]
with ThreadPoolExecutor(4) as ex:
    results = list(ex.map(one, jobs))
for ok, f, t, msg in results:
    print("ok  " if ok else "FAIL", ascii(f.name), "->", t, ascii(msg))
print(sum(r[0] for r in results), "of", len(results), "passed;", tmp)
sys.exit(not all(r[0] for r in results))
