"""Resolve known output folders; callers never accept arbitrary filesystem paths."""
import os
from pathlib import Path

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict


class OpenFolderRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')


def output_folder(store, category, relative=None, *, open_folder=False):
    root = store.root.resolve()
    allowed = root / category
    folder = (root / relative).resolve() if relative else allowed.resolve()
    if not folder.is_relative_to(allowed) or not folder.is_dir():
        raise HTTPException(404, '输出文件夹尚不存在，请先生成文档。')
    if open_folder:
        if os.name != 'nt':
            raise HTTPException(409, f'请在文件管理器打开：{folder}')
        try:
            os.startfile(str(folder))
        except OSError:
            raise HTTPException(503, f'无法打开文件管理器，可复制此路径：{folder}') from None
    return {'path': str(folder), 'opened': open_folder}
