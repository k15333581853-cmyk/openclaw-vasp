# CIF 输入

保留 CIF→POSCAR 和 OPT 的源结构引导能力，不代表新增了超胞、表面或吸附位点建模业务。
源结构放工作区内的源结构区域；OPT 入口根据元素组成引导新建或选择正式项目。项目身份与 CIF 文件名可以不同。
运行 `./linux/bin/s_vasp_go --help` 或 `./linux/bin/s_cif2poscar --help` 查看当前参数。
CIF 解析依赖 ASE；源结构、POSCAR 和 POTCAR 的元素顺序须一致。缺少元素符号时不能假装完成原子/轨道映射。
转换和准备应指向明确的新计算，不覆盖既有 run。POTCAR 库不随代码复制，原默认位置在 core/potcar/config.json，使用前按自己的部署核对。
