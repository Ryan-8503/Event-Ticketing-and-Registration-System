# 复现实验四

## 发布和运行

在 Git 仓库根目录执行；提交包展开后，命令中把 `lab3/code` 替换为 `project`、
`lab4/test` 替换为 `test`，`lab4/analyze` 替换为 `analyze`。

```text
python -m pip install -r lab4/test/requirements.txt
python lab3/code/build.py --test
python lab3/code/dist/campus.pyz demo
python lab4/analyze/run_scans.py fixed --code lab3/code
```

Windows CMD 可用 `py -3` 替换 `python`。模糊测试从仓库根目录执行：

```bat
set "PYTHONPATH=lab3/code"
py -3 lab4/test/fuzz_console.py --expect pass
```

在 Linux 使用 `PYTHONPATH=lab3/code python lab4/test/fuzz_console.py --expect pass`。
集成测试初始化合成数据，不访问外部系统。单元测试、集成测试与回归测试入口见
`project/tests`（仓库中为 `lab3/code/tests`）。

## 修复前的证据

检查 Git 基线检查点 `ba3ec0f`：含新增回归用例，但尚未修改实验三应用代码。
该版本从 `lab3/code` 运行 `python -m unittest discover -v` 可核对两败一错；
在仓库根目录运行模糊测试命令，把 `--expect pass` 改为 `--expect failure`，
可以重现普通终端输入结束时基线抛出的 EOFError。

检查点上可运行 `python lab4/analyze/run_scans.py baseline` 和
`python lab4/analyze/run_scans.py seeded`。种子只在临时副本中出现。
`baseline-*.txt` 与 `fixed-*.txt` 是两次实测输出。

## 覆盖率

进入 `lab3/code` 后运行：

```text
python -m coverage run --branch --source=campus -m unittest tests.test_lab4_unit
python -m coverage json --include="*/campus/domain.py" -o session-coverage.json
```

查看 `files → campus/domain.py → functions → require_order → summary`。
该指标是指定函数的覆盖率，不是整个项目的覆盖率。

## GitHub Actions

工作流在仓库根目录 `.github/workflows/ci.yml`。推送 `lab4-testing` 后，
打开 GitHub 的 Actions，进入 Lab 4 Python tests 的 push 运行，打开
build-and-test，截图保留工作流名称、事件和每一步已通过的标记。
报告中留有真实运行截图的位置。
