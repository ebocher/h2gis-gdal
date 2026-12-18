"""
Builds the zip of the H2GIS plugin for QGIS (Plugins > Install from ZIP, or
plugins.qgis.org).

    python qgis-plugin/build.py [--release v1.1.0] [--output dist]

The zip holds the folder h2gis/ with install_h2gis_driver.py (the
installation of the driver, shared with the script of the releases) and the
release of h2gis-gdal whose driver the plugin installs: the given tag (the
version of the plugin is the tag without its v), or "latest" by default (the
most recent release, for a build of a branch).
"""

import argparse
import os
import re
import shutil
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLUGIN = os.path.join(ROOT, "qgis-plugin", "h2gis")
INSTALLER = os.path.join(ROOT, ".github", "scripts", "install_h2gis_driver.py")


def build(release, output):
    import translations

    # i18n/*.ts -> i18n/*.qm with Qt lrelease, or the committed .qm without it
    translations.compile_all(required=False)
    version = release[1:] if re.match(r"^v\d", release) else "0.0.0"
    os.makedirs(output, exist_ok=True)
    name = os.path.join(output, "h2gis-qgis-plugin.zip")
    with zipfile.ZipFile(name, "w", zipfile.ZIP_DEFLATED) as archive:
        for folder, dirs, files in os.walk(PLUGIN):
            dirs[:] = [d for d in dirs if d != "__pycache__"]
            for file in sorted(files):
                if file.endswith((".pyc", ".ts")):  # the .qm of the .ts are in the zip
                    continue
                path = os.path.join(folder, file)
                arcname = os.path.join("h2gis", os.path.relpath(path, PLUGIN))
                if file == "metadata.txt":
                    with open(path, encoding="utf-8") as f:
                        text = re.sub(r"(?m)^version=.*$", f"version={version}", f.read())
                    archive.writestr(arcname, text)
                else:
                    archive.write(path, arcname)
        archive.write(INSTALLER, "h2gis/install_h2gis_driver.py")
        archive.writestr("h2gis/RELEASE", release + "\n")
    print(f"{name}: version {version}, driver of the release {release}")
    return name


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--release", default="latest", help='tag of h2gis-gdal (v1.1.0), or "latest"')
    parser.add_argument("--output", default=os.path.join(ROOT, "dist"))
    args = parser.parse_args()
    release = args.release
    if re.match(r"^\d", release):
        release = "v" + release
    build(release, args.output)


if __name__ == "__main__":
    main()
