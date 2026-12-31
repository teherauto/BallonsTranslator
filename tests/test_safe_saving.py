"""Saving must not damage existing files or write next to the wrong folder."""

import os

import numpy as np
import pytest

from ballontranslator.utils import io_utils
from ballontranslator.utils.io_utils import imread, imwrite
from ballontranslator.utils.proj_imgtrans import ProjImgTrans

IMAGE = np.full((8, 8, 3), 127, dtype=np.uint8)


@pytest.mark.parametrize('ext', ['.png', '.jpg', '.webp', '.jxl'])
def test_imwrite_only_changes_the_file_extension(tmp_path, ext):
    folder = tmp_path / 'comics.bmp_scans'
    folder.mkdir()

    imwrite(str(folder / 'page.bmp'), IMAGE, ext=ext)

    assert os.listdir(folder) == ['page' + ext]
    assert os.listdir(tmp_path) == ['comics.bmp_scans']
    assert imread(str(folder / ('page' + ext))).shape[:2] == (8, 8)


def test_interrupted_imwrite_keeps_the_old_image(tmp_path, monkeypatch):
    target = tmp_path / 'page.png'
    imwrite(str(target), IMAGE)
    before = target.read_bytes()

    def fail(source, destination):
        raise OSError('disk full')

    monkeypatch.setattr(io_utils.os, 'replace', fail)
    with pytest.raises(OSError, match='disk full'):
        imwrite(str(target), np.zeros_like(IMAGE))

    assert target.read_bytes() == before
    assert os.listdir(tmp_path) == ['page.png']


def test_failed_project_save_reports_the_cause(tmp_path, monkeypatch):
    project = ProjImgTrans()
    project.directory = str(tmp_path)
    project.proj_path = str(tmp_path / 'imgtrans_test.json')
    monkeypatch.setattr(project, 'to_dict', lambda: {'secret page': object()})

    with pytest.raises(Exception) as error:
        project.save()

    assert 'TypeError' in str(error.value)
    assert project.proj_path in str(error.value)
    assert 'secret page' not in str(error.value)
    assert os.listdir(tmp_path) == []
