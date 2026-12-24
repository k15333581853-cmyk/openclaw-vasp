"""Clean one calculation run safely."""

from ._pending import stop


def register(commands):
    parser = commands.add_parser("clean", help="清理阶段目录")
    parser.set_defaults(handler=lambda _args: stop("clean"))
