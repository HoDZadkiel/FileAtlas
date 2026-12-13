"""`python -m fileatlas`（工作排程器以 pythonw.exe 啟動時使用）與打包版的進入點。"""

from fileatlas.platform.service import redirect_output_if_detached


def main() -> None:
    redirect_output_if_detached()
    from fileatlas.cli import app

    app(prog_name="fileatlas")


if __name__ == "__main__":
    main()
