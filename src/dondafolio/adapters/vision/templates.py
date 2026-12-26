"""利用者の PC で作った認識用データの保存と読み込み。認識用データが何を表すかは知らない。"""
import io
import os
import tempfile
from pathlib import Path

import numpy as np

FORMAT_VERSION = 1
_VERSION_KEY = "format_version"
_PREFIX = "template/"  # 認識用データの名前が、版の番号や numpy の引数の名前とぶつからないようにする

Templates = dict[str, np.ndarray]  # 名前 -> 認識用データ。同じ名前の認識用データは最初の軸に並べる


class TemplateFileError(ValueError):
    """認識用データのファイルが壊れているか、版が違う。"""


def save_templates(path: Path, templates: Templates) -> None:
    """path のファイルを置き換える。途中で失敗したときは、元のファイルが残る。"""
    if any(array.dtype.hasobject for array in templates.values()):
        raise ValueError("数値の配列ではない認識用データは保存できない")
    arrays = {_PREFIX + name: array for name, array in templates.items()}
    arrays[_VERSION_KEY] = np.array(FORMAT_VERSION)
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=path.name, suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as file:
            np.savez(file, **arrays)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def load_templates(path: Path) -> Templates:
    """ファイルが無ければ FileNotFoundError、読めない中身なら TemplateFileError。"""
    data = path.read_bytes()
    try:
        with np.load(io.BytesIO(data), allow_pickle=False) as file:
            arrays = {key: file[key] for key in file.files}
        version = int(arrays.pop(_VERSION_KEY))
    except Exception as error:  # 壊れ方によって zipfile・zlib・numpy のさまざまな例外が出る
        raise TemplateFileError(f"認識用データのファイルが壊れている: {path}") from error
    if version != FORMAT_VERSION:
        raise TemplateFileError(f"認識用データのファイルの版が違う: {version}（読めるのは {FORMAT_VERSION}）")
    # numpy は、配列でない項目を bytes のまま返す
    if not all(key.startswith(_PREFIX) and isinstance(array, np.ndarray) for key, array in arrays.items()):
        raise TemplateFileError(f"認識用データのファイルに不明な項目があります: {path}")
    return {key.removeprefix(_PREFIX): array for key, array in arrays.items()}
