import tempfile
import unittest
from pathlib import Path
import numpy as np
from PIL import Image
from postprocess.plotters.figure_layout import content_layout,save_figure


class FigureLayoutTests(unittest.TestCase):
    def test_small_fitted_and_clipped_content(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'image.png'
            for bounds,expected in [((40,40,60,60),False),((8,8,92,92),True),((0,0,100,100),False)]:
                a=np.full((100,100,3),255,dtype=np.uint8)
                x0,y0,x1,y1=bounds;a[y0:y1,x0:x1]=0
                Image.fromarray(a).save(path)
                self.assertEqual(content_layout(path)['accepted'],expected)

    def test_outside_legend_included_in_compact_export(self):
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'image.png';fig,ax=plt.subplots(figsize=(4,3))
            ax.plot([0,1],[0,1],label='Bond 73–41: ICOHP = −1.12345 eV')
            legend=ax.legend(loc='upper center',bbox_to_anchor=(.5,-.3))
            fig.canvas.draw();renderer=fig.canvas.get_renderer()
            full=fig.get_tightbbox(renderer);box=legend.get_window_extent(renderer).transformed(fig.dpi_scale_trans.inverted())
            self.assertLessEqual(full.y0,box.y0)
            save_figure(fig,path,dpi=100)
            with Image.open(path) as im:self.assertGreaterEqual(im.height,round(full.height*100))
            plt.close(fig)
