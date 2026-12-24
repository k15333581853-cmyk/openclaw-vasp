import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import numpy as np
from PIL import Image
from core import run
from postprocess.backends.vesta import vesta_chgdiff as renderer
from postprocess.service import plot_run


def _fake_export(target):
    """Write a PNG that passes the colour and layout checks."""
    a=np.full((200,200,3),255,dtype=np.uint8)
    a[20:180,20:180]=0
    a[40:70,40:70]=[255,220,0]
    a[100:140,100:140]=[0,200,255]
    Image.fromarray(a).save(target)


class VestaChgdiffTests(unittest.TestCase):
    def test_blank_or_structure_only_image_is_not_success(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'image.png'
            Image.new('RGB',(400,300),'white').save(path)
            with self.assertRaises(RuntimeError):renderer.inspect_image(path)
            a=np.full((300,400,3),255,dtype=np.uint8)
            a[50:100,50:100]=[255,220,0];a[150:200,150:200]=[0,200,220]
            Image.fromarray(a).save(path)
            report=renderer.inspect_image(path)
            self.assertEqual(report['yellow_pixels'],2500)
            self.assertEqual(report['cyan_pixels'],2500)

    def test_service_uses_vesta_and_records_selected_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)/'run-001'
            run.write_manifest(folder,dict(stage='chgdiff',project_id='Pd',run_id='run-001'))
            image=folder/'output/vesta/test/CHGDIFF.png';image.parent.mkdir(parents=True);image.write_bytes(b'fixture')
            with patch.object(renderer,'render',return_value={'image':str(image.relative_to(folder))}) as render:
                result=plot_run(folder,'chgdiff')
            render.assert_called_once_with(folder.resolve())
            self.assertEqual(result['status'],'completed')
            self.assertEqual(result['artifacts'][0]['path'],'output/vesta/test/CHGDIFF.png')

    def test_empty_output_directory_is_removed_and_does_not_consume_a_number(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)/'run-001'
            outputs=folder/'output/vesta'
            (outputs/'plot-004').mkdir(parents=True)
            (outputs/'plot-004/CHGDIFF.png').write_bytes(b'image')
            (outputs/'plot-005').mkdir()          # 失败遗留的空目录
            (outputs/'plot-006').mkdir()          # 只剩说明文件、没有图的目录
            (outputs/'plot-006/THRESHOLD.md').write_text('x')
            self.assertEqual(renderer.next_plot_number(folder),5)
            self.assertEqual(sorted(renderer.clear_empty_plots(folder)),['plot-005','plot-006'])
            self.assertFalse((outputs/'plot-005').exists())
            self.assertFalse((outputs/'plot-006').exists())
            self.assertTrue((outputs/'plot-004/CHGDIFF.png').is_file(),'已发布图片不得删除')
            self.assertEqual(renderer.next_plot_number(folder),5)

    def test_threshold_document_requires_a_published_figure(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)/'run-001'
            run.write_manifest(folder,dict(stage='chgdiff',project_id='Pd',run_id='run-001'))
            source=folder/'output/CHGDIFF.vasp';source.parent.mkdir(parents=True);source.write_bytes(b'grid')
            with self.assertRaises(FileNotFoundError):
                renderer.threshold_document(folder,folder/'output/vesta/plot-001/CHGDIFF.png',source,(-0.5,0.25),{})

    def test_threshold_document_is_written_next_to_the_figure(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)/'run-001'
            run.write_manifest(folder,dict(stage='chgdiff',project_id='Pd',run_id='run-001'))
            source=folder/'output/CHGDIFF.vasp';source.parent.mkdir(parents=True);source.write_bytes(b'grid')
            image=folder/'output/vesta/plot-001/CHGDIFF.png';image.parent.mkdir(parents=True);image.write_bytes(b'png')
            config=json.loads(renderer.CONFIG.read_text())
            note=renderer.threshold_document(folder,image,source,(-0.5,0.25),config)
            text=note.read_text()
            self.assertEqual(str(note.relative_to(folder)),'output/vesta/plot-001/THRESHOLD.md')
            self.assertIn('VESTA 原生自动选择',text)
            self.assertIn('除以',text)
            self.assertIn('Bohr³',text)
            self.assertIn('-0.5 ~ 0.25 e/Å³',text)
            # e/Å³ → F 的方向是乘 Bohr³；写反会让随图说明里的 F 范围差 45 倍。
            from ase.units import Bohr
            self.assertIn(f"等价 F 范围 {-0.5*Bohr**3:.6g} ~ {0.25*Bohr**3:.6g}",text)
            self.assertIn('黄色 = 电子积累',text)
            self.assertIn(run.sha256(source),text)

    def test_failed_attempt_consumes_no_number_and_leaves_no_output_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);folder=root/'run-001'
            run.write_manifest(folder,dict(stage='chgdiff',project_id='Pd',run_id='run-001'))
            (folder/'output').mkdir(parents=True)
            (folder/'output/CHGDIFF.vasp').write_bytes(b'grid')
            package=root/'mcp';(package/'.venv/bin').mkdir(parents=True)
            (package/'.venv/bin/python').write_text('#!/bin/sh\n')
            env={'VESTA_MCP_ROOT':str(package)}
            with patch.dict(os.environ,env),patch.object(renderer,'native_library',return_value=Path('/tmp/lib.so')),\
                 patch.object(renderer,'VaspChargeDensity') as charge,\
                 patch('postprocess.backends.vesta.vesta_chgdiff.subprocess.run',side_effect=RuntimeError('VESTA 导出失败')):
                charge.return_value=SimpleNamespace(chg=[np.array([[[-0.1],[0.1]]])])
                with self.assertRaises(RuntimeError):renderer.render(folder)
            outputs=folder/'output/vesta'
            self.assertFalse(outputs.exists() and any(outputs.iterdir()),'失败不得留下空的输出目录')
            logs=run.log_dir(folder)/'vesta-chgdiff/plot-001/attempt-01'
            self.assertTrue((logs/'render.json').is_file())
            self.assertEqual(json.loads((logs/'render.json').read_text())['status'],'failed')

            def export(args,**kwargs):
                _fake_export(Path(args[3]))
                return SimpleNamespace(returncode=0,stdout='',stderr='')
            with patch.dict(os.environ,env),patch.object(renderer,'native_library',return_value=Path('/tmp/lib.so')),\
                 patch.object(renderer,'VaspChargeDensity') as charge,\
                 patch('postprocess.backends.vesta.vesta_chgdiff.subprocess.run',side_effect=export):
                charge.return_value=SimpleNamespace(chg=[np.array([[[-0.1],[0.1]]])])
                report=renderer.render(folder)
            self.assertEqual(report['image'],'output/vesta/plot-001/CHGDIFF.png')
            self.assertTrue((folder/'output/vesta/plot-001/CHGDIFF.png').is_file())
            self.assertFalse((folder/'output/vesta/plot-002').exists(),'失败不得占用后续编号')
            self.assertTrue((run.log_dir(folder)/'vesta-chgdiff/plot-001/attempt-02/render.json').is_file())
