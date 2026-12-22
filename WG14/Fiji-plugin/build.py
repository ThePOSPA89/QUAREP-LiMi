"""Build without Maven. Supply a local ImageJ ij.jar; requires a JDK."""
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

root = Path(__file__).resolve().parent
ij = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else None
if ij is None or not ij.is_file():
    raise SystemExit("Usage: python build.py /path/to/ij.jar")
classes = root / "build" / "classes"
classes.mkdir(parents=True, exist_ok=True)
compiler = [shutil.which("javac")] if shutil.which("javac") else ["java", "com.sun.tools.javac.Main"]
subprocess.run(compiler + ["-source", "8", "-target", "8", "-cp", str(ij), "-d", str(classes),
                          str(root / "src" / "WG14_Temperature_Analysis.java")], check=True)
destination = root / "dist" / "WG14_Temperature_Analysis.jar"
destination.parent.mkdir(exist_ok=True)
with zipfile.ZipFile(destination, "w", zipfile.ZIP_DEFLATED) as jar:
    jar.writestr("META-INF/MANIFEST.MF", "Manifest-Version: 1.0\nImplementation-Version: 1.2.2-dev\n\n")
    for file in sorted(classes.glob("*.class")):
        jar.write(file, file.name)
    for file in sorted((root / "resources").iterdir()):
        if file.is_file():
            jar.write(file, file.name)
print(destination)
