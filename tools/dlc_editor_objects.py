import argparse
import os
from pathlib import Path
import re
import struct
import subprocess
import tempfile
import xml.etree.ElementTree as ET
import zlib

from pak import read_pak, file_data
from dlc_unpack import names_of, NAME_TABLE
from dlc_convert import write_pak

MARKER = 'trials_revive_editor_objects.txt'

PACKS = {1: ('OriginofPain', 13, set(range(12))),
         2: ('RidersofDoom', 15, {0, 1, 2, 3, 4, 7, 8, 9, 10, 11, 12})}
TOKEN = re.compile(rb'<!--.*?-->|<category\b[^>]*>|</category\s*>|<subcategory\b[^>]*>', re.S)
PACKAGE = re.compile(rb'\s+package\s*=\s*([\"\'])(\d+)\1')


def PatchXml(Xml, Pack):
    _, Category, Allowed = PACKS[Pack]
    Before = ET.fromstring(Xml)
    Roots = [C for C in Before.findall('category') if C.get('id') == str(Category)]
    if len(Roots) != 1:
        raise ValueError(f'Expected one DLC category {Category}')
    Subs = Roots[0].findall('./subcategories/subcategory')
    if not Allowed <= {int(S.get('id')) for S in Subs}:
        raise ValueError('Missing expected physical subcategories')
    Active = None
    Changed = []

    def Replace(Match):
        nonlocal Active
        Tag = Match.group(0)
        if Tag.startswith(b'<!--'):
            return Tag
        if Tag.startswith(b'</'):
            Active = None
            return Tag
        Node = ET.fromstring(Tag if Tag.endswith(b'/>') else Tag[:-1] + b'/>')
        if Node.tag == 'category':
            Active = int(Node.get('id'))
        elif Active == Category and int(Node.get('id')) in Allowed:
            Restriction = Node.get('package')
            if Restriction is not None:
                if Restriction != str(Pack):
                    raise ValueError('Unexpected world restriction')
                New, Count = PACKAGE.subn(b'', Tag)
                if Count != 1:
                    raise ValueError('Unexpected package attribute syntax')
                Changed.append(int(Node.get('id')))
                return New
        return Tag

    New = TOKEN.sub(Replace, Xml)

    for Sub in Subs:
        if int(Sub.get('id')) in Changed:
            del Sub.attrib['package']
    if ET.tostring(Before) != ET.tostring(ET.fromstring(New)):
        raise ValueError('Unexpected XML changes')
    return New, Changed


def ArchiveEntry(Pathname, Pack):
    Data, Entries = read_pak(Pathname)
    Named = names_of(Data, Entries)
    if len(Named) != len(Entries) - sum(E['hash'] == NAME_TABLE for E in Entries):
        raise ValueError('Incomplete archive name table')
    Name = f'objectcategory{Pack}.xml'
    Targets = [E for N, E in Named if N.replace('\\', '/').split('/')[-1].lower() == Name]
    if len(Targets) != 1:
        raise ValueError(f'{Pathname}: expected exactly one {Name}')
    Target = Targets[0]
    Xml = file_data(Data, Target, decode_xmem=True)
    return Data, Entries, Target, Xml


def ReplaceEntry(Pathname, Pack, New):
    Data, Entries, Target, Old = ArchiveEntry(Pathname, Pack)
    if New == Old:
        return False

    Payloads = [(E['hash'], E['method'], Data[E['offset']:E['offset'] + E['packed']], E['size']) for E in Entries]
    Index = Entries.index(Target)
    Payloads[Index] = (Target['hash'], 8, zlib.compress(New, 6), len(New))
    End = max(E['offset'] + E['packed'] for E in Entries)
    Tail = Data[End:]
    Fd, Temp = tempfile.mkstemp(prefix='editor_objects_', suffix='.tmp', dir=Pathname.parent)
    os.close(Fd)
    try:
        write_pak(Temp, Payloads)
        with open(Temp, 'ab') as Out:
            Out.write(Tail)
        Result, Check, _, Xml = ArchiveEntry(Temp, Pack)
        Actual = [(E['hash'], E['method'], Result[E['offset']:E['offset'] + E['packed']], E['size']) for E in Check]
        if Actual != Payloads or Xml != New:
            raise ValueError('Archive verification failed')
        os.replace(Temp, Pathname)
    finally:
        if os.path.exists(Temp):
            os.unlink(Temp)
    return True


def CheckGame(Game):
    Exe = Game / 'datapack' / 'trialsFMX.exe'
    with Exe.open('rb') as F:
        H = F.read(4096)
    Pe = struct.unpack_from('<I', H, 0x3c)[0]
    if H[Pe:Pe+4] != b'PE\0\0' or struct.unpack_from('<I', H, Pe+8)[0] != 0x529D7E1B or struct.unpack_from('<I', H, Pe+24+56)[0] != 0x01D43000:
        raise ValueError('DLC editor support requires the verified Steam executable')
    if os.name == 'nt':
        Task = subprocess.run(['tasklist', '/fi', 'imagename eq trialsFMX.exe'], capture_output=True, check=True)
        if b'trialsfmx.exe' in Task.stdout.lower():
            raise ValueError('Close Trials Evolution before modifying its archives')


def BackupDirectory(Game, Name):
    Root = Game / 'dlc_backup'
    Target = Root / Name
    if Target.exists():
        return Target
    Legacy = {'editor_objects': 'editor_objects_pass1',
              'editor_worlds': 'editor_worlds_pass2'}
    Previous = Root / Legacy[Name]
    return Previous if Previous.is_dir() else Target


def Apply(Game, Restore=False):
    Game = Path(Game)
    CheckGame(Game)
    Marker = Game / 'datapack' / MARKER
    BackupDir = BackupDirectory(Game, 'editor_objects')
    Plans = []
    for Pack, (Folder, _, _) in PACKS.items():
        Pak = Game / 'datapack' / 'DLCContent' / Folder / 'data' / 'configs.pak'
        if not Pak.is_file():
            continue
        _, _, _, Old = ArchiveEntry(Pak, Pack)
        Backup = BackupDir / f'objectcategory{Pack}.xml'
        if Restore:
            if not Backup.is_file():
                continue
            Original = Backup.read_bytes()
            Patched, _ = PatchXml(Original, Pack)
            if Old not in (Original, Patched):
                raise ValueError(f'{Pak}: category XML changed by another update; refusing stale restore')
            New, Changed = Original, []
        else:
            New, Changed = PatchXml(Old, Pack)
            if Backup.is_file() and Old not in (Backup.read_bytes(), PatchXml(Backup.read_bytes(), Pack)[0]):
                raise ValueError(f'{Pak}: existing backup differs; review new DLC update before applying')
        Plans.append((Pack, Pak, Backup, Old, New, Changed))
    if not Plans and not Restore:
        raise ValueError('No installed DLC configs.pak found. Import the DLC first.')

    Written = []
    try:
        for Pack, Pak, Backup, Old, New, Changed in Plans:
            if not Restore and not Backup.exists():
                Backup.parent.mkdir(parents=True, exist_ok=True)
                with Backup.open('xb') as F:
                    F.write(Old)
            if ReplaceEntry(Pak, Pack, New):
                Written.append((Pack, Pak, Old))
            print(f'{Pak}: ' + ('restored' if Restore else f'{len(Changed)} world restrictions removed; subcategories {Changed}'))
        if Restore:
            Marker.unlink(missing_ok=True)
        else:
            Marker.write_text('EVO Redux physical DLC editor\n', encoding='ascii')
    except Exception:
        for Pack, Pak, Old in reversed(Written):
            ReplaceEntry(Pak, Pack, Old)
        raise


if __name__ == '__main__':
    Parser = argparse.ArgumentParser(description='Enable physical DLC objects in the track editor.')
    Parser.add_argument('game', type=Path)
    Mode = Parser.add_mutually_exclusive_group(required=True)
    Mode.add_argument('--apply', action='store_true')
    Mode.add_argument('--restore', action='store_true')
    Args = Parser.parse_args()
    Apply(Args.game, Args.restore)
