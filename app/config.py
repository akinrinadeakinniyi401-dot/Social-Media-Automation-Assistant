import os
from pathlib import Path

def env(name, default=""):
    return os.getenv(name, default).strip()

DATA = Path(env("DATA_DIR", "/var/data"))
# accounts, videos per month, storage MB
PLANS = {p: tuple(int(x) for x in env(f"PLAN_{p}", d).split(",")) for p, d in
         {"FREE": "2,5,200", "PRO": "5,50,1000", "BUSINESS": "15,200,3000"}.items()}
