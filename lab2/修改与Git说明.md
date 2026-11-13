# 实验二修改与Git说明

这是一份可继续审查的AI设计初稿。它已经保留第一次生成和AI自检修订的真实Git版本；本人修改需要由你在实际检查后追加。没有向GitHub推送本轮内容，也没有改动实验一的两个标签。

## 1 导入真实版本记录

先解压编辑材料，将 `lab2-ai-design.bundle` 放到 `E:\git`。在Windows命令提示符运行：

```bat
cd /d E:\git
git status
git bundle verify lab2-ai-design.bundle
git fetch lab2-ai-design.bundle lab2-ai-design:lab2-ai-design
git fetch lab2-ai-design.bundle refs/tags/lab2-ai-draft:refs/tags/lab2-ai-draft
git fetch lab2-ai-design.bundle refs/tags/lab2-ai-refined:refs/tags/lab2-ai-refined
git switch lab2-ai-design
git log --oneline -3
```

切换分支前先保存你已有的未提交工作。导入的分支基于实验一 lab1-final，新增内容都在 `lab2` 目录内。bundle需要原仓库已经拥有实验一最终提交 `c31fd88fed6ceacda7d33f2934677ac62e206aeb`，你原来的 `E:\git` 满足这个前提。若分支或标签已经导入，不要加 `--force` 覆盖。

## 2 实际核对和修改

先读 `实验报告.docx`，然后打开对应图或SVG。优先检查以下内容是否符合你的判断：

- 账号权限和两级审核的次序、暂停范围。
- 场次与类别的名额计算，以及候补确认期间保留名额的表示。
- 六种报名状态、独立验票标记、取消报名的条件。
- 界面是否覆盖你的实际操作习惯，包括查询、编辑、审核、候补、检票、导出、日志与申诉。
- 对尚未确认的策略，应保留待确认，或有明确依据后再补充。

需要改UML时编辑 `UML` 中的 `.puml`，用PlantUML重新生成同名PNG。需要改UI时用Inkscape打开 `UI源文件` 中的SVG，修改后以1800×1200像素导出到 `UI界面`。Inkscape与PlantUML不包含在本包内。

同步修改Word中的文字及图片，导出覆盖 `实验报告.pdf`。在 `AI使用记录.md` 末尾如实填写本人审查结论，并把真实的修改过程写进报告第九章；第十章更新实际Git记录。不要将AI-02或AI-04写成本人修改。

## 3 提交本人修改并推送

```bat
git diff --stat
git diff -- lab2/UML lab2/AI使用记录.md
git add lab2
git commit -m "lab2: revise design after manual review"
git push -u origin lab2-ai-design
git push origin lab2-ai-draft lab2-ai-refined
git rev-parse HEAD
```

`git diff`页面用 `q` 退出。提交使用你本机已设置的Git身份。最后一条命令得到本人修改的完整提交编号；可写入报告的版本记录后再提交一次文稿更新。不需要移动实验一或实验二的已有标签。

## 4 重新整理提交包

提交目录只放实验报告PDF、UML源码及图片、UI导出图片：

```text
实验2_241220057_蒋润安/
  实验报告.pdf
  UML/          7个.puml及对应7张.png
  UI界面/       12张.png
```

压缩后命名 `实验2_241220057_蒋润安.zip`。Word、SVG、AI记录和Git bundle留作编辑材料，不必放进上述提交压缩包。若你增减了界面或图，按最终内容同步更新报告与目录。
