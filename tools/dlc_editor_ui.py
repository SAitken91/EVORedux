import argparse
from pathlib import Path
import shutil
import tempfile
from dlc_editor_worlds import PatchArchive, MARKER
from dlc_editor_objects import CheckGame, BackupDirectory


def Apply(Game):
    CheckGame(Game)
    Data = Game / 'datapack'
    Archive = Game / 'build' / 'data' / 'data_misc.pak'
    if not (Data / MARKER).is_file():
        raise ValueError('DLC editor world support is not enabled. Run BUILD_DLC_EDITOR_WORLDS.bat first.')
    if not (Data / 'ubiorbitapi_r2_loader.dll').is_file():
        raise ValueError('Installed shim not found.')
    Backup = BackupDirectory(Game, 'editor_worlds')
    if not (Backup / 'data_misc.pak').is_file():
        raise ValueError('Original editor world rollback backup missing; refusing to overwrite live UI.')
    with tempfile.TemporaryDirectory(dir=Archive.parent) as Tmp:
        Stage = Path(Tmp) / 'data_misc.pak'
        shutil.copy2(Archive, Stage)
        if not PatchArchive(Stage):
            print('The editor world selection interface is already up to date.')
            return
        Previous = Backup / 'data_misc.pak.before-ui-update'
        if not Previous.exists():
            shutil.copy2(Archive, Previous)
        Stage.replace(Archive)
    print('Editor world selection interface updated. Open Editor Menu -> New Track.')
    print('Existing DLL, DLC assets and original editor backup retained.')


if __name__ == '__main__':
    Parser = argparse.ArgumentParser(description='Update the track editor world selection interface.')
    Parser.add_argument('game', type=Path)
    Apply(Parser.parse_args().game)
