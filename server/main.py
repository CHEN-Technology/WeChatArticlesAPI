import argparse
from typing import cast

import uvicorn


def parse_args():
    parser = argparse.ArgumentParser(description="WeChat Articles FastAPI server")
    _ = parser.add_argument("--host", default="0.0.0.0", help="FastAPI host")
    _ = parser.add_argument("--port", type=int, default=8000, help="FastAPI port")
    return parser.parse_args()


def main():
    args = parse_args()
    host = cast(str, args.host)
    port = cast(int, args.port)
    uvicorn.run("Modules.api:app", host=host, port=port)


if __name__ == "__main__":
    main()
