# 离线名称数据

v3.5.0 按 Steam AppID 精确匹配。下表统计名称条目，无法据此推算译名准确率。不同语言和版本的命名可能变化，社区译法及简繁转换不一定符合本地发行名。

| 来源 | 条数 | 核对方式 |
| --- | ---: | --- |
| 原有基础词典 | 319 | 保留手工整理及版本修正 |
| 常用译名 | 200 | 按 AppID 整理的常用中文名称，含非官方译名 |
| Steam 商店 | 1,495 | 简体中文环境公开标题，按返回的 AppID 匹配 |
| Steam 本地化 | 13,579 | 公开应用元数据中的简体本地化名称 |
| 原版标题 | 4,361 | 原名中的中文或双语标题 |
| 维基数据 | 2,179 | 只接受唯一对应项，英文或通用标签必须与原名规范化一致，另核对数字 |
| 商店简介 | 143 | 限开头以书名号介绍游戏自身的明确句式，排除多标题、续作引用及版本不符等情况 |

以上共 22,276 个独立 AppID。附加文件 title_hints.json.gz 另有 4,368 个手动参考。它们由本工具的游戏术语表组合生成，要求 AppID 与对应原名同时吻合，不会进入自动选择、优先级重选或待应用名称。未收录通用机器翻译模型输出。

## 数据来源

- [Steam 游戏名称本地化](https://partner.steamgames.com/doc/store/localization)及 [Steam 商店](https://store.steampowered.com/)。使用公开应用信息及部分商店条目。分发文件中不含账号、库清单、访问凭据、商店简介全文或图片。商标和游戏名称归各自权利人所有。
- [Wikidata 的 Steam 应用编号属性 P1733](https://www.wikidata.org/wiki/Property:P1733)，[结构化数据采用 CC0](https://www.wikidata.org/wiki/Wikidata:Copyright)。中文标签优先使用 zh-cn 和 zh-hans，其次使用 zh，经 OpenCC 转换繁体字形。
- 目录基于 [Steam Games Dataset v67](https://www.kaggle.com/datasets/fronkongames/steam-games-dataset/versions/67)，许可见同目录 CATALOG_LICENSE.txt。数据包含部分测试版和附加内容。分类目录的游戏总数不同于词典命中数。
- 常用名可参考发行方页面，如 [育碧《英灵乱战》](https://zh-cn.ubisoft.com/games/brawlhalla)。

## 维护词典

仅构建时需要安装 opencc-python-reimplemented。无需运行构建脚本即可使用随包词典。更新 tools/reviewed_names.json 可维护人工核对的名称。准备以下公开快照后在项目根目录运行 `python tools/build_dictionary.py 快照目录`。原始快照不随便携版分发。

- titles.json 按字符串 AppID 存放数组，第一项为分类目录原名。
- pics/*.json 以字符串 AppID 为键，每项依次记录 Steam 公开原名和简中本地化标题。
- 可选的 schineseCN/*.json 以 AppID 对应商店简中标题。store/*.json 每项为商店标题与简介组成的数组。
- wiki.json、wiki_en2.json、wiki_mul.json 使用 Wikidata SPARQL 的 JSON 结果格式，变量 id、item、name 分别为 P1733 值、条目 URI 和带语言的标签，对应中文、英文及通用标签查询。
- 使用 `python -m unittest tests.test_offline_dictionary` 检查词条、来源、用户覆盖规则和离线候选。更新数据时同步调整本文统计。
