import argparse
import os
from pathlib import Path
import shutil
import struct
import tempfile
import zlib
from dlc_editor_bikes import actions, action, constant_pool, push_values, push, tags
from dlc_editor_objects import CheckGame, Apply, PACKS, ArchiveEntry, BackupDirectory
from pak import read_pak, file_data
from dlc_unpack import names_of
from dlc_convert import write_pak

MENUS = ('GameEntry.swf', 'EditorUIPC.swf', 'EditorUI.swf', 'EditorMenu.swf')
MARKER = 'trials_revive_editor_worlds.txt'
STAMP = b'DlcEditorWorldPicker'
STAMP_SUFFIX = b'WorldPicker\0'
_POOL = []


def Method(Code, Name):
    Pool = constant_pool(Code)
    Acts = actions(Code)
    for I, (O, Op, P) in enumerate(Acts):
        if Op not in (0x8e, 0x9b) or not I:
            continue
        _, Prev, PP = Acts[I-1]
        V = push_values(PP) if Prev == 0x96 else []
        if V and V[-1][0] in (8, 9) and Pool[int.from_bytes(V[-1][1], 'little')] == Name:
            Start = O + 3 + len(P)
            return Start, Start + int.from_bytes(P[-2:], 'little')
    raise ValueError(f'Method not found: {Name!r}')


def Replace(Code, Start, End, New):


    Delta = len(New) - (End - Start)
    Old = bytearray(Code)
    Acts = actions(Code)
    Boundaries = {O for O, _, _ in Acts} | {len(Code)}
    if Start not in Boundaries or End not in Boundaries:
        raise ValueError('Edit does not align to actions')
    def Move(O):
        if O <= Start:
            return O
        if O >= End:
            return O + Delta
        raise ValueError('External branch enters replaced action range')
    for O, Op, P in Acts:
        if Start <= O < End:
            continue
        if Op in (0x8e, 0x9b):
            B = O + 3 + len(P)
            E = B + int.from_bytes(P[-2:], 'little')
            if B <= Start and End <= E:
                struct.pack_into('<H', Old, B-2, E-B+Delta)
        elif Op in (0x99, 0x9d):
            E = O+5
            T = E + int.from_bytes(P, 'little', signed=True)

            NewE = E + (Delta if O >= End else 0)
            struct.pack_into('<h', Old, O+3, Move(T)-NewE)
    return bytes(Old[:Start]) + New + bytes(Old[End:])


def P(*Values):

    Payload = b''
    for V in Values:
        if isinstance(V, bytes):
            Payload += push(('c',_POOL.index(V)))[3:] if V in _POOL else b'\0' + V + b'\0'
        else:
            Payload += push(V)[3:]
    return action(0x96, Payload)


def Global(Name):
    return P(Name) + b'\x1c'


def Member(Name):
    return P(Name) + b'\x4e'


def CallGlobal(Obj, MethodName, *Args):
    return P(*Args, len(Args)) + Global(Obj) + P(MethodName) + b'\x52'


def CallThis(MethodName, *Args):
    return P(*Args, len(Args), ('reg', 1), MethodName) + b'\x52\x17'


def Instance():
    return Global(b'trialsFmx') + Member(b'EditorUIPC') + Member(b'instance')


def NewTrack():
    return CallGlobal(b'EditorGameCode', b'NewCustomTrack') + b'\x17' + CallGlobal(b'EditorGameCode', b'ShowEditorMenu') + b'\x17'


def DecodePush(Payload, Pool):
    return [Pool[int.from_bytes(V,'little')] if T in (8,9) else V[:-1] if T == 0 else (T,int.from_bytes(V,'little')) for T,V in push_values(Payload)]


def Calls(Code, Name, MethodName):
    Start, End = Method(Code, Name)
    Pool = constant_pool(Code)
    return [(O, Op, V) for O, Op, V in actions(Code, Start, End) if Op == 0x96 and MethodName in DecodePush(V, Pool)]


def PatchNewTrackHandler(Code, Name):
    global _POOL
    _POOL = constant_pool(Code)
    if STAMP_SUFFIX in Code:
        return Code
    Start, End = Method(Code, Name)
    Acts = actions(Code, Start, End)
    Pool = constant_pool(Code)

    Matches = [I for I,(_,Op,V) in enumerate(Acts) if Op == 0x96 and b'NewCustomTrack' in DecodePush(V,Pool)]
    if len(Matches) != 1: raise ValueError('Unexpected New Track sequence')
    I = Matches[0]

    Cut = Acts[I-2][0]
    assert Acts[I-1][1] == 0x1c and Acts[I+1][1] == 0x52 and Acts[I+2][1] == 0x17


    Blob = Instance() + P(b'worldData') + CallGlobal(b'GameCode', b'getWorldInfos') + b'\x4f'
    Blob += P(1,1,2) + Instance() + Member(b'worldData') + P(b'splice') + b'\x52\x17'

    Blob += Instance() + P(b'selectedWorldIdx', 0) + b'\x4f'
    Blob += Instance() + P(STAMP, True) + b'\x4f'
    Blob += P(0) + Instance() + P(b'showWorldSelector') + b'\x52\x17'
    return Replace(Code, Cut, End, Blob)


def PatchShortcut(Code):
    return PatchNewTrackHandler(Code, b'_newTrack')


def PatchEditorMenu(Code):


    return PatchNewTrackHandler(Code, b'NewTrack')


def PatchController(Code):


    global _POOL
    _POOL = constant_pool(Code)
    Start, End = Method(Code, b'onKeyDown')
    A = actions(Code, Start, End)
    Expected = [(4, 1), b'receiveKeyPresses']
    if A[0][1] != 0x96 or DecodePush(A[0][2], _POOL) != Expected or A[1][1] != 0x4e:
        raise ValueError('Unexpected editor input gate')
    Selector = P(('reg',1), b'worldSelectorOn') + b'\x4e\x11'
    Cut = A[2][0]
    if Code[Cut:Cut+len(Selector)] == Selector:
        return Code
    if [Op for _,Op,_ in A[2:5]] != [0x4c, 0x12, 0x9d]:
        raise ValueError('Unexpected input gate branch')


    Result = Replace(Code, Start, Cut, Code[Start:Cut] + Selector)
    Validate(Result)
    return Result


def PatchUI(Code):
    global _POOL
    _POOL = constant_pool(Code)
    if STAMP_SUFFIX in Code: return PatchController(Code)

    Start, End = Method(Code, b'handle_world_click')
    Matches = Calls(Code, b'handle_world_click', b'_initEditorUIPC')
    assert len(Matches) == 1
    O = Matches[0][0]

    Code = Replace(Code, O, End, P(('reg',1), STAMP, False) + b'\x4f' + NewTrack() + Code[O:End])

    Start, End = Method(Code, b'_StartWorldLoading')
    Pending = b'DlcEditorWorldPending'


    Arm = P(('reg',1), b'_exitTimeoutId') + action(0x96,b'\x03') + b'\x4f'
    Arm += P(('reg',1), Pending, True) + b'\x4f'
    Code = Replace(Code, Start, End, Arm + Code[Start:End])


    Start, End = Method(Code, b'worldLoadFinished')
    Old = Code[Start:End]
    Finish = P(('reg',1), Pending, False) + b'\x4f' + P(('reg',1), STAMP, False) + b'\x4f' + NewTrack()
    Guard = P(('reg',1), Pending) + b'\x4e\x12' + action(0x9d,struct.pack('<h',len(Finish)))
    Code = Replace(Code, Start, End, Guard+Finish+Old)

    Start, End = Method(Code, b'onKeyDown')
    Matches = Calls(Code,b'onKeyDown',b'ExitEditor')

    assert len(Matches) == 1, Matches
    O, _, Payload = Matches[0]
    A = actions(Code,O,End)
    assert A[1][1] == 0x52 and A[2][1] == 0x17
    E = A[2][0]+1
    Cancel = P(('reg',1), STAMP, False) + b'\x4f' + CallThis(b'hideWorldSelector') + CallThis(b'_initEditorUIPC')
    Code = Replace(Code,O,E,Cancel)
    return PatchController(Code)


def Validate(Code):
    Acts = actions(Code)
    Edges = {O for O,_,_ in Acts} | {len(Code)}
    for O,Op,V in Acts:
        if Op in (0x99,0x9d):
            if O+5+int.from_bytes(V,'little',signed=True) not in Edges:
                raise ValueError(f'Invalid branch destination {O:x}')
        if Op in (0x8e,0x9b):
            if O+3+len(V)+int.from_bytes(V[-2:],'little') not in Edges:
                raise ValueError(f'Invalid function boundary {O:x}')


def PatchSwf(Swf, Name):
    if Swf[:3] == b'CWS': Body = Swf[:8] + zlib.decompress(Swf[8:])
    elif Swf[:3] == b'FWS': Body = Swf
    else: raise ValueError('Unexpected SWF header')
    First = 8+(5+4*(Body[8]>>3)+7)//8+4
    Out = bytearray(Body[:First]); Previous = First; Seen = set()
    for Pos, Tag, H, N in tags(Body,First):
        End = Pos+H+N
        Data = Body[Pos+H:End]
        New = None
        if Tag == 59:
            try: Pool = constant_pool(Data[2:])
            except ValueError: Pool=[]
            for Class, Func in ((b'EditorUIPC',PatchUI),(b'EditorUIPC_ShortcutFuncs',PatchShortcut),(b'EditorMenu',PatchEditorMenu)):
                if Class in Pool[:4]:
                    if Class in Seen: raise ValueError('Duplicate class in movie')
                    Seen.add(Class)
                    New=Data[:2]+Func(Data[2:]); Validate(New[2:])
        Out += Body[Previous:Pos]
        Out += Body[Pos:End] if New is None or New==Data else struct.pack('<HI',(Tag<<6)|63,len(New))+New
        Previous=End
    Out+=Body[Previous:]
    Expected = {b'EditorUIPC', b'EditorUIPC_ShortcutFuncs'}
    if Name in ('GameEntry.swf','EditorMenu.swf'): Expected.add(b'EditorMenu')
    if Seen != Expected: raise ValueError(f'Missing/unexpected editor classes in {Name}: {Seen!r}')
    Out[4:8]=struct.pack('<I',len(Out))
    if Out==Body: return Swf
    return bytes(Out[:8])+zlib.compress(Out[8:],9) if Swf[:3]==b'CWS' else bytes(Out)


def PatchArchive(Pathname):
    Data, Entries=read_pak(Pathname)
    Named=dict(names_of(Data,Entries)); Changes={}
    for Name in MENUS:
        E=Named[Name]; Old=file_data(Data,E); New=PatchSwf(Old,Name)
        if New!=Old: Changes[E['hash']]=New
    if not Changes: return False
    Payloads=[(E['hash'],8,zlib.compress(Changes[E['hash']],9),len(Changes[E['hash']])) if E['hash'] in Changes else (E['hash'],E['method'],Data[E['offset']:E['offset']+E['packed']],E['size']) for E in Entries]
    Tail=Data[max(E['offset']+E['packed'] for E in Entries):]
    Fd,Temp=tempfile.mkstemp(dir=Pathname.parent,suffix='.tmp'); os.close(Fd)
    try:
        write_pak(Temp,Payloads)
        with open(Temp,'ab') as F: F.write(Tail)
        D2,E2=read_pak(Temp)
        assert [(E['hash'],E['method'],D2[E['offset']:E['offset']+E['packed']],E['size']) for E in E2]==Payloads
        for E in E2:
            if E['hash'] in Changes: assert file_data(D2,E)==Changes[E['hash']]
        os.replace(Temp,Pathname)
    finally:
        if os.path.exists(Temp): os.unlink(Temp)
    return True


def Install(Game, Dll=None, Restore=False):
    Game=Path(Game); CheckGame(Game)
    Data=Game/'datapack'; Archive=Game/'build'/'data'/'data_misc.pak'
    Shim=Data/'ubiorbitapi_r2_loader.dll'; Marker=Data/MARKER
    Backup=BackupDirectory(Game, 'editor_worlds')
    if Restore:
        for Name,Dest in (('data_misc.pak',Archive),('previous_shim.dll',Shim)):
            if not (Backup/Name).is_file(): raise ValueError('DLC editor world backup incomplete')
        if not Marker.exists(): raise ValueError('DLC editor world support is not enabled; refusing to overwrite files with a stale backup')
        shutil.copy2(Backup/'data_misc.pak',Archive); shutil.copy2(Backup/'previous_shim.dll',Shim)
        Marker.unlink(missing_ok=True); print('Restored the previous UI and DLL (DLC object catalog retained)'); return
    if Dll is None or not Dll.is_file() or not Shim.is_file(): raise ValueError('Build shim and install EVO Redux first')
    if not (Data/'trials_revive_editor_objects.txt').is_file(): raise ValueError('Install DLC editor object support first')
    for Pack,(Folder,_,_) in PACKS.items():
        P=Data/'DLCContent'/Folder/'data'; Config=P/'configs.pak'
        if not Config.is_file() or not (P/'data.pak').is_file(): raise ValueError(f'Import {Folder} first')
        ArchiveEntry(Config,Pack)
        D,E=read_pak(P/'data.pak'); Names=dict(names_of(D,E)); Template=f'tracks/track_empty{Pack}.trk'
        T=file_data(D,Names[Template]);
        if T[:4]!=bytes.fromhex('deadbabe'): raise ValueError(f'{Folder} template is not converted to PC magic; update DLC first')
        from dlc_editor_track_check import Inspect
        if Inspect(T)[0]!=Pack: raise ValueError(f'{Folder} template world mismatch')
    Backup.mkdir(parents=True,exist_ok=True)

    with tempfile.TemporaryDirectory(dir=Backup) as Tmp:
        Tmp=Path(Tmp); Stage=Tmp/'data_misc.pak'; shutil.copy2(Archive,Stage); PatchArchive(Stage)
        for Name,Src in (('data_misc.pak',Archive),('previous_shim.dll',Shim)):
            if not Marker.exists() or not (Backup/Name).exists(): shutil.copy2(Src,Backup/Name)
        shutil.copy2(Archive,Tmp/'current.pak'); shutil.copy2(Shim,Tmp/'current.dll')
        WasEnabled=Marker.exists()
        try:
            Apply(Game)
            shutil.copy2(Stage,Archive); shutil.copy2(Dll,Shim)
            Marker.write_text('EVO Redux editor worlds\n',encoding='ascii')
        except Exception:
            shutil.copy2(Tmp/'current.pak',Archive); shutil.copy2(Tmp/'current.dll',Shim)
            if not WasEnabled: Marker.unlink(missing_ok=True)
            raise
    print('DLC editor world support installed. Select New Track to open the world selector.')


if __name__=='__main__':
    Parser=argparse.ArgumentParser(description='Enable native DLC world selection in the track editor.'); Parser.add_argument('game',type=Path)
    Parser.add_argument('--dll',type=Path); Parser.add_argument('--restore',action='store_true')
    Args=Parser.parse_args(); Install(Args.game,Args.dll,Args.restore)
