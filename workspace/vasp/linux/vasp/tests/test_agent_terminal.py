"""Real Linux PTY tests for Chinese erase and strict line-level input recovery."""
import io
import json
import os
from pathlib import Path
import select
import subprocess
import sys
import termios
import tempfile
import time
import unittest
from core.agent.terminal import read_question,utf8_terminal


class TerminalTests(unittest.TestCase):
    def test_chinese_backspace_with_default_non_utf8_pty(self):
        master,slave=os.openpty()
        try:
            attrs=termios.tcgetattr(slave);attrs[0]&=~termios.IUTF8
            termios.tcsetattr(slave,termios.TCSANOW,attrs)
            with os.fdopen(os.dup(slave),'rb',buffering=0) as stream:
                with utf8_terminal(stream):
                    self.assertTrue(termios.tcgetattr(slave)[0]&termios.IUTF8)
                    os.write(master,'查任务再'.encode()+b'\x7f'+'在跑\n'.encode())
                    self.assertEqual(stream.readline().decode('utf-8'),'查任务在跑\n')
            self.assertFalse(termios.tcgetattr(slave)[0]&termios.IUTF8)
        finally:os.close(master);os.close(slave)

    def test_flag_restored_on_exception(self):
        master,slave=os.openpty()
        try:
            attrs=termios.tcgetattr(slave);attrs[0]&=~termios.IUTF8
            termios.tcsetattr(slave,termios.TCSANOW,attrs)
            with os.fdopen(os.dup(slave),'rb',buffering=0) as stream:
                with self.assertRaises(RuntimeError):
                    with utf8_terminal(stream):raise RuntimeError('interrupted')
            self.assertFalse(termios.tcgetattr(slave)[0]&termios.IUTF8)
        finally:os.close(master);os.close(slave)

    def test_invalid_line_does_not_corrupt_following_question(self):
        stream=io.TextIOWrapper(io.BytesIO(b'bad\xe5\x86\xff\n'+ '看看 Pd\n'.encode('utf-8')),encoding='utf-8')
        output=io.StringIO()
        with self.assertRaises(UnicodeDecodeError):read_question(stream=stream,output=output)
        self.assertEqual(read_question(stream=stream,output=output),'看看 Pd')
        with self.assertRaises(EOFError):read_question(stream=stream,output=output)

    def test_text_only_stream_keeps_content(self):
        text='指定 73 号原子的 d 轨道'
        self.assertEqual(read_question(stream=io.StringIO(text+'\n'),output=io.StringIO()),text)

    def test_real_readline_chinese_arrows_history_and_bad_encoding(self):
        root=Path(__file__).resolve().parents[1]
        script='''
import json,sys
from pathlib import Path
sys.path.insert(0,sys.argv[1])
from core.agent.terminal import read_question
answers=[]
for i in range(6):
    try:answers.append(read_question('Q'+str(i)+'> '))
    except UnicodeError:answers.append('INVALID_UTF8')
Path(sys.argv[2]).write_text(json.dumps(answers,ensure_ascii=False))
'''
        inputs=[
            '查看Pd任务'.encode()+b'\x1b[D'*2+'当前'.encode()+b'\x1b[C'*2+'状态'.encode()+b'\r',
            b'\x1b[A'+b'\x1b[D'*2+'实时'.encode()+b'\r',
            '新问题'.encode()+b'\x1b[A\x1b[B\r',
            '查任务再'.encode()+b'\x7f'+'在跑\r'.encode(),
            b'bad\xff\r',
            '下一条正常\r'.encode(),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            answer=Path(tmp)/'answers.json';master,slave=os.openpty()
            attrs=termios.tcgetattr(slave);attrs[0]&=~termios.IUTF8
            termios.tcsetattr(slave,termios.TCSANOW,attrs)
            env=dict(os.environ,LC_ALL='C.UTF-8',TERM='xterm')
            process=subprocess.Popen([sys.executable,'-c',script,str(root),str(answer)],
                                     stdin=slave,stdout=slave,stderr=slave,env=env)
            received=b''
            try:
                for index,payload in enumerate(inputs):
                    marker=('Q'+str(index)+'> ').encode();deadline=time.monotonic()+10
                    while marker not in received:
                        if time.monotonic()>deadline:self.fail('Readline prompt timeout')
                        ready,_,_=select.select([master],[],[],.1)
                        if ready:received+=os.read(master,65536)
                    os.write(master,payload)
                self.assertEqual(process.wait(timeout=10),0)
                self.assertEqual(json.loads(answer.read_text()),[
                    '查看Pd当前任务状态','查看Pd当前任务实时状态','新问题',
                    '查任务在跑','INVALID_UTF8','下一条正常'])
                self.assertFalse(termios.tcgetattr(slave)[0]&termios.IUTF8)
            finally:
                if process.poll() is None:process.kill();process.wait()
                os.close(master);os.close(slave)


if __name__=='__main__':unittest.main()
