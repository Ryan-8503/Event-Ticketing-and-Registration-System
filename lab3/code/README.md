# 校园活动票务与报名系统

## 运行与构建

需要 Python 3.11 或更新版本，运行时无需第三方库。以下命令在
`lab3\code` 目录执行；Windows 可用 `py -3` 替代 `python`。

```bat
py -3 -m campus demo
py -3 build.py --test
py -3 dist\campus.pyz demo
```

`demo` 在临时数据库演示两级审核、报名、候补、验票、统计、名单导出和申诉；
结束后会清理临时文件。`build.py` 会编译 Python 字节码并构建
`dist/campus.pyz`。`--test` 在生成程序包前运行隔离数据库测试。
只想运行测试时可用 `py -3 -m unittest discover -v`。

可选代码风格检查（已安装 Ruff 时）：`ruff check .` 和 `ruff format --check .`。

## 自己体验交互界面

```bat
py -3 -m campus --db demo.sqlite3 demo-init
py -3 -m campus --db demo.sqlite3 shell
```

每个空数据库只需执行一次 `demo-init`。演示账号密码均为
`Demo2026!`，仅适用于该演示库。`admin` 是一级管理员，`reviewer`
是二级管理员，`organizer` 是组织者，`checker` 是检票员，
`alice`、`bob`、`carol` 是参与者。

启动后逐行输入：

```text
login alice
find
detail 1
apply 1 1 alice-one
card 1
logout
login bob
apply 1 1 bob-one
join-waitlist 2
mine
```

输入 `login` 后会单独提示密码；输入时屏幕不回显。`apply` 参数依次为
名额池编号、活动版本、请求编号；重试使用同一请求编号。上述编号适用于新建的示例库。
输入 `help` 查看全部命令，或用 `命令 --help` 查看参数，`exit` 退出。
时间参数使用本地时间，如 `2026-12-01T14:00`；带偏移的写法也可用。
带空格的内容或路径用双引号括起来。

## 从空库使用

```bat
py -3 -m campus --db local.sqlite3 init admin "复审老师"
py -3 -m campus --db local.sqlite3 shell
```

在终端登录管理员后用 `create-user --help` 查看账号管理参数。
组织者通过 `new-event`、`session`、`category`、`ticket-type`
和 `pool` 配置草稿，`submit 活动编号 publish` 发起审核。审核员用
`reviews`、`review 申请编号`、`decide 申请编号 yes` 处理。
`assign` 为活动授权检票员；验票时输入 `card` 生成的凭证字符串。
管理员可用 `backup 文件名.sqlite3` 保存一致性快照，打开快照可检查恢复结果。
保留原文件，测试恢复时使用新路径。

这是单机课程原型。SQLite 串行提交写事务；测试覆盖两条并发请求不超卖，
没有做 5000 人在线压力测试。候补逾期通过相关操作或 `sweep` 整理；
统计或 `settle` 时结算结束场次的缺席。用于演示的电子凭证为文本令牌。
