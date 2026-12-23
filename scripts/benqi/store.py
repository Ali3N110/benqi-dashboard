"""Small file helpers: atomic JSON and monthly JSON-lines caches."""
import json
import os


def load(path, default=None):
    if not os.path.exists(path):
        return default
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def save(path, obj, indent=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8", newline="\n") as f:
        json.dump(obj, f, indent=indent, separators=None if indent else (",", ":"), allow_nan=False)
        f.write("\n")
    os.replace(path + ".tmp", path)


class Daily:
    """One JSON object per UTC day, kept in one file per year: data/cache/<name>/2026.jsonl."""

    def __init__(self, root, name):
        self.dir, self.rows, self.dirty = os.path.join(root, name), {}, set()
        if os.path.isdir(self.dir):
            for fn in sorted(os.listdir(self.dir)):
                if fn.endswith(".jsonl"):
                    with open(os.path.join(self.dir, fn), encoding="utf-8") as f:
                        for line in f:
                            if line.strip():
                                r = json.loads(line)
                                self.rows[r["d"]] = r

    def put(self, d, row):
        self.rows[d] = {"d": d, **row}
        self.dirty.add(d[:4])

    def write(self):
        os.makedirs(self.dir, exist_ok=True)
        for y in sorted(self.dirty):
            p = os.path.join(self.dir, y + ".jsonl")
            with open(p + ".tmp", "w", encoding="utf-8", newline="\n") as f:
                for d in sorted(k for k in self.rows if k[:4] == y):
                    f.write(json.dumps(self.rows[d], separators=(",", ":"), allow_nan=False) + "\n")
            os.replace(p + ".tmp", p)
        self.dirty.clear()