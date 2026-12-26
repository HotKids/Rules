"""Verify the two optional integration fixtures before the read-only CI tests."""
import hashlib
import os
from pathlib import Path

from _common import fetch_url
from module_sync.loon_convert import PARSER_URL, PARSER_SHA256


QX_SHA256 = "48bd012c7a98c804c6a4d0608ffe00034bec7ed8c52921f96c451968fece53dd"


def prepare():
    parser = fetch_url(PARSER_URL, "Rules-integration-tests", total_timeout=45)
    # The QX compiler embeds its upstream verbatim. Never execute an automatically
    # updated script until the new digest has been reviewed.
    module = Path("Surge/Module/Scripts/blockads-qx.js").read_text(encoding="utf-8")
    upstream = module.split("// BEGIN UPSTREAM SOURCE\n", 1)[1].split("\n// END UPSTREAM SOURCE", 1)[0]
    fixtures = (("SCRIPT_HUB_PARSER", parser, PARSER_SHA256),
                ("QX_RUNTIME_UPSTREAM", upstream, QX_SHA256))
    for name, content, digest in fixtures:
        if hashlib.sha256(content.encode()).hexdigest() != digest:
            raise ValueError(f"{name} fixture checksum mismatch; review the upstream change")
    with open(os.environ["GITHUB_ENV"], "a", encoding="utf-8") as env:
        for name, content, _ in fixtures:
            path = Path(os.environ["RUNNER_TEMP"]) / (name + ".cjs")
            path.write_text(content, encoding="utf-8")
            print(f"{name}={path}", file=env)


if __name__ == "__main__":
    prepare()
