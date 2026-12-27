"""Sign the final direct download and its single-release Sparkle feed."""
import plistlib
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

BUNDLE = "com.popcorn.linkget.menubar"
SITE = "https://github.com/Popcornnnnnnnn/linkget/releases/"
NS = "http://www.andymatuschak.org/xml-namespaces/sparkle"
ET.register_namespace("sparkle", NS)


def sign(tools, image, plist, output):
    def command(tool, *args):
        return subprocess.check_output([tools / tool, "--account", BUNDLE, *args], text=True).strip()

    info = plistlib.loads(plist.read_bytes())
    version = info["CFBundleShortVersionString"]
    if (info["CFBundleIdentifier"] != BUNDLE or info["SUFeedURL"] != SITE + "latest/download/appcast.xml"
            or info["SUPublicEDKey"] != command("generate_keys", "-p")
            or image.name != "LinkGet-macOS-arm64.dmg"
            or not all(info[key] for key in ("SUVerifyUpdateBeforeExtraction", "SURequireSignedFeed",
                                              "SURequireFeedBundleIdentifier"))):
        raise SystemExit("Unexpected update configuration in mounted app")
    signature = command("sign_update", "-p", image)
    command("sign_update", "--verify", image, signature)
    rss = ET.Element("rss", version="2.0")
    channel = ET.SubElement(rss, "channel")
    ET.SubElement(channel, "title").text = "LinkGet"
    ET.SubElement(channel, ET.QName(NS, "bundleIdentifier")).text = BUNDLE
    item = ET.SubElement(channel, "item")
    ET.SubElement(item, "title").text = f"LinkGet {version}"
    ET.SubElement(item, "link").text = SITE
    for name, field in (("version", "CFBundleVersion"), ("shortVersionString", "CFBundleShortVersionString"),
                        ("minimumSystemVersion", "LSMinimumSystemVersion")):
        ET.SubElement(item, ET.QName(NS, name)).text = info[field]
    ET.SubElement(item, "enclosure", {ET.QName(NS, "edSignature"): signature},
                  url=SITE + f"download/v{version}/" + image.name, length=str(image.stat().st_size),
                  type="application/octet-stream")
    ET.indent(rss)
    ET.ElementTree(rss).write(output, encoding="utf-8", xml_declaration=True)
    command("sign_update", output)
    command("sign_update", "--verify", output)


if __name__ == "__main__":
    sign(*(Path(arg) for arg in sys.argv[1:]))
