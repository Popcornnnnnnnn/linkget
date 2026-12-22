"""Generate the tap formula from a release archive and its embedded metadata."""
import argparse
from email.parser import Parser
import hashlib
import json
from pathlib import Path
import tarfile

parser = argparse.ArgumentParser()
parser.add_argument("archive", type=Path)
parser.add_argument("--url", required=True)
parser.add_argument("--pan-arm64", type=Path, required=True, help="linkget-pan-darwin-arm64.tar.gz from the same release")
parser.add_argument("--pan-amd64", type=Path, required=True, help="linkget-pan-darwin-amd64.tar.gz from the same release")
parser.add_argument("--output", type=Path, required=True)
args = parser.parse_args()
with tarfile.open(args.archive) as archive:
    member = next(item for item in archive.getmembers() if item.name.count("/") == 1 and item.name.endswith("/PKG-INFO"))
    metadata = Parser().parsestr(archive.extractfile(member).read().decode())
version = metadata["Version"]
digest = hashlib.sha256(args.archive.read_bytes()).hexdigest()
def ruby(value):
    return json.dumps(value).replace("#{", "\\#{")


def pan(path):
    """The release publishes linkget-pan next to the source archive."""
    return ruby(args.url.rsplit("/", 1)[0] + "/" + path.name), hashlib.sha256(path.read_bytes()).hexdigest()


url = ruby(args.url)
args.output.parent.mkdir(parents=True, exist_ok=True)
args.output.write_text('''class Linkget < Formula
  desc "Save post photos, videos, audio, and articles to macOS Photos or a folder"
  homepage "https://github.com/Popcornnnnnnnn/linkget"
  url %s
  version "%s"
  sha256 "%s"
  license "MIT"

  depends_on "cryptography"
  depends_on "deno"
  depends_on "exiftool"
  depends_on "ffmpeg"
  depends_on "gallery-dl"
  depends_on :macos
  depends_on "python@3.14"
  depends_on "yt-dlp"

  resource "linkget-pan" do
    on_arm do
      url %s
      sha256 "%s"
    end
    on_intel do
      url %s
      sha256 "%s"
    end
  end

  def install
    libexec.install "src/linkget"
    resource("linkget-pan").stage { bin.install "linkget-pan" }
    (bin/"linkget").write <<~SH
      #!/bin/sh
      exec "#{formula_opt_bin("python@3.14")}/python3.14" "#{libexec}/linkget/cli.py" "$@"
    SH
  end

  def caveats
    <<~EOS
      Run linkget and paste a post link. Use --folder to save to the current folder.
      Run linkget install-menubar to add the macOS app.
      Use linkget config to view or change your default save destination.
      Verified owned copies may be cleaned; shared or uncertain originals are retained.
      Uninstalling does not remove your downloads or saved account data.
    EOS
  end

  test do
    assert_match "%s", shell_output("#{bin}/linkget --version")
    assert_match "release", shell_output("#{bin}/linkget install-menubar --dest #{testpath}/apps --dry-run --json")
    system formula_opt_bin("python@3.14")/"python3.14", "-c", "import cryptography"
    assert_match "upgrade", shell_output("#{bin}/linkget upgrade --help")
    assert_match "Instagram", shell_output("#{bin}/linkget sites")
    assert_match "--folder [FOLDER]", shell_output("#{bin}/linkget help")
    assert_match "Public access", shell_output("LINKGET_HOME=#{testpath}/data #{bin}/linkget auth")
    with_env("LINKGET_HOME" => "#{testpath}/data") do
      assert_match "\\"binary_ready\\": true", shell_output("#{bin}/linkget pan providers --json")
      assert_match "Photos", shell_output("#{bin}/linkget config")
      assert_match "Saved", shell_output("#{bin}/linkget config --folder")
      assert_match "Current folder", shell_output("#{bin}/linkget config")
    end
  end
end
''' % (url, version, digest, *pan(args.pan_arm64), *pan(args.pan_amd64), version))
print(args.output)
