"""Build local Hunspell pairs from pinned Japanese and Chinese lexicons."""
import re
from pathlib import Path
from zipfile import ZipFile
from typing import Callable, Iterator


_RAW = 'https://raw.githubusercontent.com/'
LEXICONS = {
    'ja_JP': 'https://codeload.github.com/taku910/mecab/zip/61b90ba6e669dc2d7d533d4a80d206f3b31d52b1',
    'zh_CN': _RAW + 'fxsjy/jieba/67fa2e36e72f69d9134b8a1037b83fbb070b9775/jieba/dict.txt',
    'zh_TW': _RAW + 'APCLab/jieba-tw/2bd4c0913cdadc865879b21a00c78e28ef1ba2c5/jieba/dict.txt',
}
_HAN = '㐀-䶿一-鿿豈-﫿\U00020000-\U000323af'
_CHINESE = re.compile(f'[{_HAN}]+')
PATTERNS = {
    'ja_JP': re.compile(f'[{_HAN}ぁ-ゖァ-ヺー々ゝゞヽヾ]+'),
    'zh_CN': _CHINESE,
    'zh_TW': _CHINESE,
    'ko_KR': re.compile('[가-힣ᄀ-ᇿㄱ-ㆎ]+'),
}


def build_pair(path: Path, download: Callable[[str, Path], None]) -> None:
    locale = path.stem
    url = LEXICONS[locale]
    raw = path.with_suffix('.raw')
    download(url, raw)
    matches = PATTERNS[locale].fullmatch
    words = set()
    if locale == 'ja_JP':
        with ZipFile(raw) as archive:
            root = 'mecab-' + url.rsplit('/', 1)[1] + '/mecab-ipadic/'
            # IPADIC's English notice ends with two non-text 0xf7 bytes.
            notice = archive.read(root + 'COPYING').rstrip(b'\xf7\r\n').decode('ascii')
            for filename in archive.namelist():
                if filename.startswith(root) and filename.endswith('.csv'):
                    with archive.open(filename) as rows:
                        for row in rows:
                            word = row.split(b',', 1)[0].decode('euc_jp')
                            if matches(word):
                                words.add(word)
    else:
        license_file = path.with_suffix('.license')
        download(url.rsplit('/', 2)[0] + '/LICENSE', license_file)
        notice = license_file.read_text(encoding='utf8')
        with raw.open(encoding='utf8') as rows:
            for row in rows:
                word = row.partition(' ')[0]
                if matches(word):
                    words.add(word)
    if len(words) < 100000 or 'Copyright' not in notice:
        raise ValueError(f'Incomplete lexicon: {locale}')
    path.write_text(f'{len(words)}\n' + '\n'.join(sorted(words)) + '\n', encoding='utf8')
    comments = '\n'.join('# ' + line for line in notice.splitlines())
    path.with_suffix('.aff').write_text(f'SET UTF-8\n# {url}\n{comments}\n', encoding='utf8')


def segment(run: str, known: Callable[[str], bool]) -> Iterator[str]:
    """Minimize unknown characters, then token count, without greedy dead ends.

    >>> list(segment('日本語学', {'日本語', '日本', '語学'}.__contains__))
    ['日本', '語学']
    """
    n = len(run)
    costs = [(0, 0)] * (n + 1)
    ends = [0] * n
    for i in range(n - 1, -1, -1):
        unknown, count = costs[i + 1]
        costs[i] = (unknown + 1, count + 1)
        ends[i] = i + 1
        # Bound work per character even for an entire unspaced OCR paragraph.
        for j in range(min(n, i + 12), i, -1):
            unknown, count = costs[j]
            score = unknown, count + 1
            if score < costs[i] and known(run[i:j]):
                costs[i], ends[i] = score, j
    i = 0
    while i < n:
        yield run[i:ends[i]]
        i = ends[i]
