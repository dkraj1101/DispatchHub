"""Evaluate expected source matches against the running FastAPI server."""
import argparse
import json
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--modes", nargs="+", choices=["keyword", "semantic", "hybrid"], default=["keyword"])
    args = parser.parse_args()
    cases = json.loads(Path(__file__).with_name("evaluation.json").read_text(encoding="utf-8-sig"))
    for mode in args.modes:
        hits = 0
        for case in cases:
            body = json.dumps({"customer": case["customer"], "question": case["question"], "mode": mode, "generate": False}).encode()
            request = Request(args.url.rstrip("/") + "/api/copilot/query", data=body, headers={"Content-Type": "application/json"})
            try:
                with urlopen(request, timeout=60) as response:
                    sources = json.load(response)["sources"]
            except HTTPError as error:
                parser.exit(1, f"{mode} failed with HTTP {error.code}: {error.read().decode()}\n")
            expected = case["expected"]
            hit = (any(row["title"] == expected["title"] and row["page"] == expected["page"] for row in sources)
                   if expected else not sources)
            hits += hit
            if not hit:
                print(f"{mode} miss: {case['customer']} / {case['question']}")
        print(f"{mode}: {hits}/{len(cases)} expected results")


if __name__ == "__main__":
    main()

