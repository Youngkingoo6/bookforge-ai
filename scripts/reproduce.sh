#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p .cache .tools output evidence
if [[ ! -f .cache/openstax-physics.pdf ]]; then
  curl -fLsS --retry 2 \
    https://d3bxy9euw4e147.cloudfront.net/oscms-prodcms/media/documents/UniversityPhysicsVolume1-LR.pdf \
    -o .cache/openstax-physics.pdf.part
  mv .cache/openstax-physics.pdf.part .cache/openstax-physics.pdf
fi
if [[ ! -f .tools/epubcheck-5.4.0.zip ]]; then
  curl -fLsS --retry 2 https://github.com/w3c/epubcheck/releases/download/v5.4.0/epubcheck-5.4.0.zip \
    -o .tools/epubcheck-5.4.0.zip.part
  mv .tools/epubcheck-5.4.0.zip.part .tools/epubcheck-5.4.0.zip
fi
echo '33350c61038e71dfb3d45a76aed04bf5481e6d5500cb780f6e98db8bbd15a28c  .tools/epubcheck-5.4.0.zip' | sha256sum -c -
unzip -qo .tools/epubcheck-5.4.0.zip -d .tools
uv venv --allow-existing --python 3.14.5 .venv
uv pip sync --python .venv/bin/python requirements-phase1.txt
.venv/bin/python scripts/build_benchmark.py
staging="$(mktemp -d output/.phase1-stage.XXXXXX)"
trap 'rm -rf -- "$staging"' EXIT
.venv/bin/python scripts/run_baseline.py --out "$staging" --metrics evidence/baseline.json
{
  java -jar .tools/epubcheck-5.4.0/epubcheck.jar --version
  java -jar .tools/epubcheck-5.4.0/epubcheck.jar --failonwarnings "$staging/bookforge-phase1.epub"
} 2>&1 | tee evidence/epubcheck.txt
cp -a "$staging/assets" output/
cp "$staging/bookir.json" output/bookir.json
mv "$staging/bookforge-phase1.epub" output/bookforge-phase1.epub

/usr/bin/time -f 'wall_seconds=%e peak_rss_kib=%M exit=%x' \
  ebook-convert output/bookforge-phase1.epub output/bookforge-phase1.azw3 2>&1 | tee evidence/calibre.txt
ebook-convert output/bookforge-phase1.azw3 .cache/azw3-roundtrip.epub > .cache/calibre-roundtrip.log 2>&1
.venv/bin/python scripts/check_delivery.py | tee evidence/delivery.json
sha256sum output/pdf/benchmark.pdf output/bookforge-phase1.epub output/bookforge-phase1.azw3 > evidence/sample-sha256.txt
