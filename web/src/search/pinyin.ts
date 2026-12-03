/**
 * 零依赖拼音首字母。
 *
 * 命令面板要支持「输入 ywd 找到 英伟达」，但项目不想为此引入 pinyin 依赖
 * （体积 + 词库维护）。这里用 `Intl.Collator("zh-Hans-CN")` 做**边界比较**：
 * 中文排序规则本身就是按拼音排列的，因此每个汉字落在「23 个拼音首字母边界字」
 * 的哪个区间里，就决定了它的声母。
 *
 * 实测（Node 22 / ICU 完整）：`英伟达 → ywd`、`贵州茅台 → gzmt`、
 * `腾讯控股 → txkg`、`比特币 → btb`。
 *
 * 已知偏差：多音字按单字主读音（`工商银行 → gsyx`，正确应为 gsyh），
 * 用 `PINYIN_OVERRIDES` 按词覆盖修补。
 *
 * 本文件不 import 任何模块（`tsconfig.search-tests.json` 的 rootDir 就是这里），
 * 因此可以被 `node --test` 直接单测。
 */

/**
 * 按词覆盖表：键是中文词，值是正确首字母。
 *
 * 只收录「多音字导致单字主读音出错」的高频标的词；普通词走算法即可。
 */
export const PINYIN_OVERRIDES: Record<string, string> = {
  工商银行: "gsyh",
  招商银行: "zsyh",
  建设银行: "jsyh",
  农业银行: "nyyh",
  中国银行: "zgyh",
  交通银行: "jtyh",
  中国平安: "zgpa",
  中国石油: "zgsy",
  中国石化: "zgsh",
  中国移动: "zgyd",
  中国联通: "zglt",
  中国电信: "zgdx",
  长江电力: "cjdl",
  华能国际: "hngj",
  中芯国际: "zxgj",
  北方华创: "bfhc",
  紫金矿业: "zjky",
  洛阳钼业: "lymy",
  万华化学: "whhx",
  隆基绿能: "ljln",
  宁德时代: "ndsd",
  比亚迪: "byd",
  阿里巴巴: "albb",
  京东集团: "jdjt",
  小米集团: "xmjt",
  美团点评: "mtdp",
  快手科技: "kstj",
  中概互联: "zghl",
};

/** 拼音首字母边界字：某个汉字 >= 该边界字（中文排序）即属于这个声母区间。 */
const BOUNDARIES: readonly (readonly [string, string])[] = [
  ["a", "阿"],
  ["b", "八"],
  ["c", "擦"],
  ["d", "搭"],
  ["e", "蛾"],
  ["f", "发"],
  ["g", "噶"],
  ["h", "哈"],
  ["j", "击"],
  ["k", "喀"],
  ["l", "垃"],
  ["m", "妈"],
  ["n", "拿"],
  ["o", "哦"],
  ["p", "啪"],
  ["q", "期"],
  ["r", "然"],
  ["s", "撒"],
  ["t", "塔"],
  ["w", "挖"],
  ["x", "昔"],
  ["y", "压"],
  ["z", "匝"],
];

/** 覆盖表按键长降序，保证「中国银行」优先于「中国」。 */
const OVERRIDE_KEYS: readonly string[] = Object.keys(PINYIN_OVERRIDES)
  .sort((a, b) => b.length - a.length);

const HAN_RE = /[\u4e00-\u9fff]/;
const ASCII_RE = /[A-Za-z0-9]/;

let collator: Intl.Collator | null = null;

/**
 * 取得中文排序器。
 *
 * Electron 打包环境若 ICU 不完整，`Intl.Collator` 可能退化成默认排序，
 * 此时边界比较不可靠——宁可返回空串（拼音匹配失效），也不要给出错误的首字母。
 */
function zhCollator(): Intl.Collator | null {
  if (collator) return collator;
  try {
    const created = new Intl.Collator("zh-Hans-CN");
    if (!/^zh/i.test(created.resolvedOptions().locale)) return null;
    collator = created;
    return collator;
  } catch {
    return null;
  }
}

/** 单个汉字的声母；无法判定时返回空串。 */
function initialOf(char: string): string {
  const cmp = zhCollator();
  if (!cmp) return "";
  let initial = "";
  for (const [letter, boundary] of BOUNDARIES) {
    if (cmp.compare(char, boundary) >= 0) initial = letter;
    else break;
  }
  return initial;
}

/**
 * 文本 → 拼音首字母串。
 *
 * - 汉字取声母（先查 `PINYIN_OVERRIDES` 的词覆盖，再走边界比较）；
 * - ASCII 字母数字原样保留（转小写），方便 `nvda`、`0700` 这类代码查询；
 * - 其余字符（空格、标点、全角符号）跳过。
 */
export function pinyinInitials(text: string): string {
  const source = String(text || "");
  if (!source) return "";
  let out = "";
  let index = 0;
  while (index < source.length) {
    let overridden = false;
    for (const key of OVERRIDE_KEYS) {
      if (source.startsWith(key, index)) {
        out += PINYIN_OVERRIDES[key];
        index += key.length;
        overridden = true;
        break;
      }
    }
    if (overridden) continue;
    const char = source[index];
    if (HAN_RE.test(char)) out += initialOf(char);
    else if (ASCII_RE.test(char)) out += char.toLowerCase();
    index += 1;
  }
  return out;
}
