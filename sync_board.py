"""Update the job board artifact (https://claude.ai/artifact/RXKtpjgV7u4H2jwusEY1uH) from a MacBook Claude session.

The page reads its job list from a published jobs.json file (statuses and notes stay in the artifact's database).
Run: python3 sync_board.py  -> writes data/jobs.json and copies it to $OUT (default: ./jobs.json next to the repo)
Then Claude publishes it with publish_files (as "jobs.json") to the artifact. Headless Claude on the Mini can't publish.
"""
import json, os, shutil, sys
import sweep

board = json.load(open(sweep.BOARD))
out = [{"id": sweep.doc_id(j), **{k: j.get(k) for k in sweep.FIELDS}} for j in board]
path = os.path.join(os.path.dirname(sweep.BOARD), "jobs.json")
json.dump(out, open(path, "w"), ensure_ascii=False)
dest = sys.argv[1] if len(sys.argv) > 1 else None
if dest: shutil.copy(path, dest)
print(f"{len(out)} jobs -> {dest or path}")
print("https://claude.ai/artifact/RXKtpjgV7u4H2jwusEY1uH")
