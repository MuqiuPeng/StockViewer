# data-imports

终端导出的落地区。GF-Trader(以后还有别的终端)把行情导到这里,`scripts/`
下的 importer 只读这里——导出目录在终端里可以自选,所以固定成这一个路径,
当作终端和 data-service 之间的约定,两边都不用猜对方存到哪了。

## 怎么放

把终端的导出目录指到:

```
data-imports/gf-trader/incoming/
```

一个终端一个子目录(`gf-trader/`、以后 `ths/` 之类),每个子目录下三个阶段:

```
data-imports/
  gf-trader/
    incoming/     ← 终端导出到这里
    processed/    ← 成功入库后,importer 把原文件移到这里
    failed/       ← 解析失败的留在这里,保留原文件以便排查
```

`processed/` 和 `failed/` 由 importer 在第一次运行时自动创建,现在还没有。

## importer 会守的几条(等建好后)

- **只收写完的文件**:一个文件 mtime 连续若干秒没变,才认为导出完成,避免读到写一半的。
- **幂等**:以 `(symbol, dataSource, date)` 为键 upsert,所以重复导入、或两次导出有重叠,都不会出问题——可以放心每天全量导一次。
- **收完移走**:成功进 `processed/`,失败进 `failed/` 并保留原文件。
- **入库后校验**:报出这次入了几只、最新日期是几号,对不上就报错,不让过期或残缺的导出悄悄进库。

## git

这些是一个安装自己攒下来的行情数据,deny-by-default,跟仓库根的 `/data/` 一样
——只有这个 README 和目录骨架(`.gitkeep`)进版本库,克隆下来知道约定,但不带任何人的数据。
