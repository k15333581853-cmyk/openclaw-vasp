"""Strict UTF-8 terminal input; canonical Chinese erase must remove whole characters."""
from contextlib import contextmanager
import sys
import termios

_EDITOR=None


def init_line_editor():
    """Use the standard-library GNU Readline; history stays in this process."""
    global _EDITOR
    if _EDITOR is None:
        import readline
        readline.parse_and_bind('set editing-mode emacs')
        for sequence,action in [('\\e[D','backward-char'),('\\e[C','forward-char'),
                                ('\\e[A','previous-history'),('\\e[B','next-history'),
                                ('\\eOD','backward-char'),('\\eOC','forward-char'),
                                ('\\eOA','previous-history'),('\\eOB','next-history'),
                                ('\\e[H','beginning-of-line'),('\\e[F','end-of-line'),
                                ('\\e[3~','delete-char')]:
            readline.parse_and_bind('"'+sequence+'": '+action)
        readline.set_auto_history(False)
        _EDITOR=readline
    return _EDITOR


@contextmanager
def utf8_terminal(stream):
    fd=None;changed=False;original=0
    try:
        if stream.isatty() and hasattr(termios,'IUTF8'):
            fd=stream.fileno();attrs=termios.tcgetattr(fd)
            original=attrs[0]&termios.IUTF8
            if not original:
                attrs[0]|=termios.IUTF8
                termios.tcsetattr(fd,termios.TCSANOW,attrs);changed=True
    except (AttributeError,OSError,ValueError,termios.error):
        pass
    try:
        yield
    finally:
        if changed:
            try:
                # Restore only our flag, preserving any other terminal changes.
                attrs=termios.tcgetattr(fd)
                attrs[0]=(attrs[0]&~termios.IUTF8)|original
                termios.tcsetattr(fd,termios.TCSANOW,attrs)
            except (OSError,ValueError,termios.error):pass


def read_question(prompt='你：',stream=None,output=None):
    stream=sys.stdin if stream is None else stream
    output=sys.stdout if output is None else output
    with utf8_terminal(stream):
        if stream is sys.stdin and output is sys.stdout and stream.isatty() and output.isatty():
            editor=init_line_editor()
            question=input(prompt)
            question.encode('utf-8',errors='strict')
            if question.strip() and not question.startswith('/'):
                last=editor.get_history_item(editor.get_current_history_length())
                if last!=question:editor.add_history(question)
            return question
        print(prompt,end='',file=output,flush=True)
        binary=getattr(stream,'buffer',None)
        if binary is not None:
            # Read one raw line before decoding so a bad line cannot consume the
            # following request or silently change atom numbers/parameters.
            raw=binary.readline()
            if not raw:raise EOFError
            return raw.rstrip(b'\r\n').decode('utf-8',errors='strict')
        line=stream.readline()
        if not line:raise EOFError
        return line.rstrip('\r\n')
