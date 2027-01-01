"""`python -m fileatlas`（工作排程器以 pythonw.exe 啟動時使用）與打包版的進入點。"""

import sys

from fileatlas.platform.service import redirect_output_if_detached


def main() -> None:
    if sys.argv[1:] == ["--pdf-worker"]:  # 主程序啟動的 PDF 子程序（extractors/pdf_process.py）
        from fileatlas.extractors.pdf_process import serve

        return serve()
    redirect_output_if_detached()
    from fileatlas.cli import app

    app(prog_name="fileatlas")


if __name__ == "__main__":
    main()
