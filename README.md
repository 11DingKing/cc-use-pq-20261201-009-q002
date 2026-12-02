# 修复材料保管仓

本地保管仓为文物数字修复工作室保存原始扫描、课堂预览和来源记录。每个封存版本拥有自己独立的材料清单，待收件可在封存前复核。课堂包只能包含经过独立审批的具体预览，档案包由管理员经办。程序用同一内容指纹识别不同路径的复用，原始扫描和来源记录的内容不得通过其他预览路径复制到课堂包。

## 运行

需要 Python 3.11、SQLite 3.37 及以上版本和支持目录文件描述符的 Unix 文件系统。程序使用标准库。在项目根目录运行。

```sh
python3 -m conservault --help
python3 -B -m unittest discover -s tests -v
python3 -m compileall -q conservault
PYTHONPATH=. python3 -B tests/acceptance.py
```

端到端示例使用临时目录和合成件，办理实际封存、复核、交付、完整性隔离和恢复。材料本身不会作为程序执行。

## 开设工作台

应把本地命令视为受操作系统保护的管理接口，在受信任的工作站上运行。操作权限以工作站用户和文件系统保护为边界。命令的人员编号使用工作室岗位登记，在事先受控的操作环境中进行授权判断。不同人员应由值班工作流确认身份。仓库、缓存和临时区只供运行用户使用。向外部保管人员交付时，先准备独立的受限目录。输入和输出路径的父目录应使用真实目录。

```sh
mkdir -p -m 700 local
python3 -m conservault vault --root local/vault init archivist
python3 -m conservault vault --root local/vault staff-set workshop restorer --actor archivist
python3 -m conservault vault --root local/vault staff-set supervisor reviewer --actor archivist
python3 -m conservault vault --root local/vault item-register bronze-handle 合成铜柄 --actor archivist
python3 -m conservault describe --input fixtures/catalog.json --source fixtures/model > local/incoming.json
python3 -m conservault vault --root local/vault stage bronze-intake --input local/incoming.json --source fixtures/model --actor workshop
python3 -m conservault vault --root local/vault stage-seal bronze-intake --actor workshop
```

编目接口接受材料编号、已封存父版本、来件编号、办理原因及文件目录。首版父版本为 0。每份附带内容位于分类同名目录 `scan`、`preview` 或 `provenance`。预览属于同份清单中的某个原始扫描，只支持 UTF-8 说明和简单三列坐标文本。生成的申报清单包含文件长度和 SHA-256。保管操作拒绝未申报项目、链接、路径冲突、执行权限、失配指纹和过量数据。直接入库和先收件再封存使用同一套完整性规则。已封存版本不再修改，更新需引用最新父版本。

## 交付

用 `packet-request` 申请课堂或档案交付，提供 `packet`、`item`、`revision`、`audience`、`paths`、`label` 和 UTC Unix 秒格式的 `until`。选择范围精确到当版文件路径，`classroom` 只包含可用的预览，`archive` 由管理员经办。另一名有复核资格的人员使用 `packet-review` 确认。随后用 `export-queue` 和 `export-prepare` 准备交付包。每份 ZIP 都有可核验清单，课堂 ZIP 不包含原件路径。管理员可用 `custody-proof` 取得历史交付指纹，接收方通过可信途径取得指纹后可独立验证文件。

`handoff` 要求提前登记此次操作的独立编号和目标目录。若复制后程序退出但完成记录尚未写入，可在同一目录用原编号重试。成功移交后的副本如果丢失，应重新登记移交。程序从未覆盖同名的其他内容。权限撤销、超期、材料冻结、对象隔离以及新的受限引用都会影响未来的出库。已交给另一方保存的文件仍需要按实际交付记录追查和处置。

## 净化审核与来源范围

课堂预览可能同时包含可教学形状和仅准保管人员查看的来源信息。课堂包不再只凭“文件格式可用”出库：每个课堂预览必须先有一份绑定实际核验内容的净化案卷，复核人员可据此核对来源范围、净化措施和审核依据。

1. `fragment-register` 由修复岗或档案岗登记来源片段。整份原件或字节区间都可登记，程序从封存原件实测片段 SHA-256 并校验边界；片段按内容指纹识别，改名或换路径不改变其身份。
2. `sanitization-register` 建立净化案卷，登记该预览涉及的来源片段范围（`included` 为实际保留、其余为已排除）、净化措施和审核依据。程序会重新读取保管仓中的预览与原件，逐项实测：片段字节是否如申报那样存在或不存在、预览是否与受限或隔离对象同字节。核验结果与案卷指纹一并封存。
3. `sanitization-review` 由另一名有复核资格的人员独立复核；经办人不能复核本人案卷。复核时重新执行全部实测，预览在登记后被改动、片段被收回或实测结果变化都会被拒绝，既有审批不能沿用到不同字节。
4. 课堂 `packet-request` 只接受持有已批准案卷、且案卷保留范围中没有受保护片段的预览。`packet-diagnose` 和 `release-list` 说明每个预览的案卷编号、受阻片段和阻塞原因；`preview-source` 追加该预览的全部净化历史与片段范围。
5. `fragment-protect` 可单独收回某个来源片段（归属歧义或追加保护），事件只追加不改写。依赖该片段且标记为保留的待发预览会停下来等核对；同一器物上能证明只用其他片段的合法预览仍可交付。`fragment-release` 须由另一名有权人员核对后办理。已签认的案卷、交付和审计记录始终保留。
6. 净化依据只存在于私有索引：课堂 ZIP 的清单不含原件路径、`derived_from`、片段描述或复核记录，`custody-proof`/`verify-packet` 同样不披露这些字段。档案包仍由管理员经办并保留完整来源。索引副本（`backup-index`）包含来源片段、净化案卷和保护事件表，供有权人员离线追溯。

## 复核与恢复

`inspect-version --hold` 和分批 `scrub` 可对照已封存指纹。隔离同一内容会影响所有引用该内容的版本。需要另一名有权限的人员提供一致原件或复核已恢复内容后才可解除。日常值班可先看 `stage-impact`、`packet-diagnose`、`item-summary` 和 `impact`。

`reconcile-list` 区分等待准备、实际已写入但尚未登记、缺少缓存、异常缓存和已撤回缓存。管理员可用 `reconcile-export` 恢复和隔离。索引副本通过 `backup-index` 导出并使用 `verify-index` 核对，可用 `compare-index` 和现有实物比较。索引副本只包含档案和审计数据，原始内容另由保管仓持有。恢复到生产环境前需核对实物、权限和未确认移交记录。
