from pathlib import Path
from scripts.kimi_advisor import LITERATURE_DB

if __name__ == "__main__":
    source = Path(__file__).resolve().parent / "demo" / "literature.db"
    data = source.read_bytes()
    LITERATURE_DB.parent.mkdir(parents=True, exist_ok=True)
    try:
        with LITERATURE_DB.open("xb") as output:
            output.write(data)
    except FileExistsError:
        print("已有文献库，保留原文件。")
    else:
        print("已安装 10 篇演示文献。")
