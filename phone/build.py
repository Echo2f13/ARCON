"""Makes the phone app: phone/dist/ARCON.apk. All tools are in tools/android, nothing is installed on the PC.

    python build.py             build it
    python build.py --install   and put it on the phone that is connected by USB

It works at the lowest priority, so the PC stays free for other things.
"""

import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

from mend import mend

PHONE = Path(__file__).resolve().parent
ROOT = PHONE.parent
TOOLS = ROOT / "tools" / "android"
BUILD = PHONE / "build"
APK = PHONE / "dist" / "ARCON.apk"
BT = next((TOOLS / "build-tools").glob("*/aapt2.exe")).parent
ANDROID = next((TOOLS / "platform").glob("**/android.jar"))
JRE = next((TOOLS / "jre").glob("*/bin/java.exe")).parent
JARS = [TOOLS / "sherpa/classes.jar", TOOLS / "downloads/kotlin-stdlib-2.0.21.jar"]
MODEL = next((TOOLS / "kws").glob("*"))
LIBS = TOOLS / "libs-dex"
KEY = PHONE / "key.p12"  # updates must be signed with the same key: keep it. Its password only satisfies the tool.
PASS = "arcon-phone"
# Made for Android 9 in its own words: Android lets only such apps switch Wi-Fi and Bluetooth themselves (Switches.java).
MIN, TARGET, VERSION = "31", "28", 14

# "Hey ARCON" the way the model hears it, from many voices: "he harkon", "hey argan", and with an o as many Indian voices say it,
# "hey or gan". ":2.0" helps the name along, "#0.15" is how sure it has to be. Compared on 176 sounds (27 December 2026): of
# 48 calls from nearby this list hears 47, the 36 spellings before it 27; from across a room 26 and 2; of 36 calls with the phone's own voices 36 and 35.
HEY, HE = "▁HE Y", "▁HE"
NAMES = [f"{hey} {ar} {k} {on}" for hey in (HEY, HE) for ar in ("▁A R", "▁HA R") for k in ("C", "K", "CH", "G") for on in ("ON", "AN")]
NAMES += [f"{HEY} ▁A C ON", f"{HE} ▁A C ON", f"{HEY} ▁HA W K ON", f"{HEY} ▁HA R K IN"]
_ENDS = ["C ON", "C AN", "K ON", "K AN", "K IN", "CH ON", "CH AN", "▁CON", "▁K HA N", "▁K UN", "G AN", "G ON"]
NAMES += [f"{HEY} ▁OR {end}" for end in _ENDS] + [f"{HE} ▁OR {end}" for end in _ENDS if end != "K IN"]
NAMES += [f"{HEY} ▁A W {end}" for end in (*_ENDS[:5], "G AN", "G ON")] + [f"{HE} ▁A W K ON", f"{HE} ▁A W K AN"]
NAMES += [f"{hey} {rest}" for rest in ("▁A R K IN", "▁O C C AN", "▁A C C ON") for hey in (HEY, HE)]
NOT_ME = [name.replace(HEY, "▁OKAY", 1) for name in NAMES if name.startswith(HEY)]  # "Okay ARCON" is for the PC
OLD, NEW = ":2.0 #0.15", ":1.5 #0.2"  # for the 36 with an "ah", and for the others


def run(*command, **more):
    r = subprocess.run([str(c) for c in command], creationflags=subprocess.IDLE_PRIORITY_CLASS, capture_output=True, text=True, encoding="utf-8", errors="replace", **more)
    if r.returncode:
        sys.exit(f"{Path(str(command[0])).name} failed:\n{(r.stdout + r.stderr)[:6000]}")
    return r.stdout


def java(jar, main, *args):
    return run(JRE / "java.exe", "-XX:ActiveProcessorCount=2", "-Xmx1500m", "-cp", jar, main, *args)


def home() -> str:
    """The home server's address in the user's private network. It is not in the code."""
    file = PHONE / "home.txt"
    if not file.exists():
        sys.exit("Write the home server's address, like arcon.example.ts.net, into phone/home.txt first.")
    return file.read_text("utf-8").strip()


def main():
    shutil.rmtree(BUILD, ignore_errors=True)
    ui, kws, classes = BUILD / "assets/ui", BUILD / "assets/kws", BUILD / "classes"
    for folder in (ui, kws, classes, APK.parent):
        folder.mkdir(parents=True, exist_ok=True)

    run("node", ROOT / "voice-test/brain/node_modules/esbuild/bin/esbuild", PHONE / "ui/src/app.ts", "--bundle", "--format=iife", "--target=chrome120", f"--outfile={ui / 'app.js'}", "--log-level=warning")
    for file in (PHONE / "ui").iterdir():
        if file.is_file():
            shutil.copy2(file, ui)
    for part, name in (("encoder", "*.int8.onnx"), ("decoder", "*-64.onnx"), ("joiner", "*.int8.onnx")):
        shutil.copy2(next(MODEL.glob(part + name)), kws / f"{part}.onnx")
    model, mended = mend((kws / "encoder.onnx").read_bytes())
    if len(mended) != 6:
        sys.exit(f"The wake-word model is not the one mend.py knows: {mended}")
    (kws / "encoder.onnx").write_bytes(model)
    shutil.copy2(MODEL / "tokens.txt", kws)
    (kws / "keywords.txt").write_text("".join(f"{n} {how} @{tag}\n" for tag, how, names in (("HEY_ARCON", OLD, NAMES[:36]), ("HEY_ARCON", NEW, NAMES[36:]), ("OKAY_ARCON", NEW, NOT_ME)) for n in names), "utf-8", newline="\n")

    values = BUILD / "home/values"
    values.mkdir(parents=True)
    (values / "home.xml").write_text(f'<resources><string name="home">{home()}</string></resources>', "utf-8")
    run(BT / "aapt2.exe", "compile", "--dir", PHONE / "res", "-o", BUILD / "res.zip")
    run(BT / "aapt2.exe", "compile", "--dir", BUILD / "home", "-o", BUILD / "home.zip")
    raw = BUILD / "raw.apk"
    run(BT / "aapt2.exe", "link", "-o", raw, "-I", ANDROID, "--manifest", PHONE / "AndroidManifest.xml", "-A", BUILD / "assets", "--java", BUILD / "gen", "--min-sdk-version", MIN, "--target-sdk-version", TARGET,
        "--version-code", VERSION, "--version-name", VERSION, "-0", "onnx", "-0", "woff2", "--auto-add-overlay", BUILD / "res.zip", BUILD / "home.zip")

    path = ";".join(map(str, JARS))
    print(java(TOOLS / "downloads/ecj-3.47.0.jar", "org.eclipse.jdt.internal.compiler.batch.Main", "-8", "-bootclasspath", f"{ANDROID};{BT / 'core-lambda-stubs.jar'}", "-proc:none", "-warn:none", "-encoding", "UTF-8", "-cp", path, "-d", classes, PHONE / "src", BUILD / "gen"), end="")
    d8 = lambda *what: java(BT / "lib/d8.jar", "com.android.tools.r8.D8", "--release", "--min-api", MIN, "--lib", ANDROID, *what)
    if not LIBS.exists():
        LIBS.mkdir()
        d8("--output", LIBS, *JARS)  # these stay the same, so once is enough
    d8("--output", BUILD, *classes.rglob("*.class"), *LIBS.glob("*.dex"), *(x for jar in JARS for x in ("--classpath", jar)))

    with zipfile.ZipFile(raw, "a") as z:
        for dex in BUILD.glob("classes*.dex"):
            z.write(dex, dex.name, zipfile.ZIP_DEFLATED)
        z.write(TOOLS / "sherpa/jni/arm64-v8a/libsherpa-onnx-jni.so", "lib/arm64-v8a/libsherpa-onnx-jni.so", zipfile.ZIP_STORED)
    APK.unlink(missing_ok=True)
    run(BT / "zipalign.exe", "-P", "16", "4", raw, APK)
    if not KEY.exists():
        run(JRE / "keytool.exe", "-genkeypair", "-keystore", KEY, "-storetype", "PKCS12", "-storepass", PASS, "-alias", "arcon", "-keyalg", "RSA", "-keysize", "3072", "-validity", "18000", "-dname", "CN=ARCON")
    java(BT / "lib/apksigner.jar", "com.android.apksigner.ApkSignerTool", "sign", "--ks", KEY, "--ks-pass", f"pass:{PASS}", "--v4-signing-enabled", "false", APK)
    print(f"Made {APK} ({APK.stat().st_size / 1e6:.0f} MB)")
    if "--install" in sys.argv:
        print(run(ROOT / "tools/platform-tools/adb.exe", "install", "-r", APK, stdin=subprocess.DEVNULL).strip())


if __name__ == "__main__":
    main()
