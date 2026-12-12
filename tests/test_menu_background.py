import hashlib
from pathlib import Path
import shutil
import struct
import sys
import tempfile
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from menu_settings import (PatchSwf, StageArchive, MENU_HASHES,
                        DecodeMatrix, BACKUP_NAME, MOVIES, BG_ROW, BG_STAMP)
from menu_background import Alias, FindLayers, PACKS, LAYERS
from menu_texture import ReadTexture, Decode, NormalizeTexture, HEADER
from dlc_convert import write_pak
from dlc_events import name_hash
from dlc_unpack import NAME_TABLE
from dlc_editor_bikes import constant_pool, tags
from menu_settings import Validate
from dlc_unpack import names_of
from pak import read_pak, file_data
import menu_settings


def Movie(Data):
    return Data[:8]+zlib.decompress(Data[8:]) if Data[:3]==b'CWS' else Data


def MovieTags(Data):
    Body=Movie(Data)
    First=8+(5+4*(Body[8]>>3)+7)//8+4
    for O,T,H,N in tags(Body,First):
        yield T,Body[O+H:O+H+N]


def VerifyMenu(Data,Name,Mask=7):
    Classes=0; Layouts=0
    for T,P in MovieTags(Data):
        if T==59:
            try: Pool=constant_pool(P[2:])
            except ValueError: continue
            if b'OptionsGameplay' not in Pool[:5]: continue
            Classes+=1
            Validate(P[2:])
            for Text in (BG_ROW, BG_STAMP+str(Mask).encode(), b'MENU BACKGROUND', b'EVOR_MENU_BG_SET_', b'Random'):
                assert Text+b'\0' in P
        if T==39 and BG_ROW+b'\0' in P:
            Layouts+=1; Rows=[]
            for O,K,H,N in tags(P,4):
                D=P[O+H:O+H+N]
                if K!=26 or b'GameSetting' not in D: continue
                Rows.append((struct.unpack_from('<H',D,1)[0],D[3:5],DecodeMatrix(D[5:D.index(b'GameSetting')]),D[D.index(b'GameSetting'):-1]))
            assert len(Rows)==4
            assert len({R[0] for R in Rows})==4 and len({R[1] for R in Rows})==1
            assert len({R[2][0] for R in Rows})==1
            assert [R[2][1] for R in Rows]==[640,2040,3440,4840]
            assert Rows[-1][-1]==BG_ROW
    assert Classes==1 and Layouts==int(Name=='OptionsGameplay.swf')


def PackedEntries(Pathname):
    D,E=read_pak(Pathname)
    return {N:hashlib.sha256(D[X['offset']:X['offset']+X['packed']]).digest() for N,X in names_of(D,E)}


def Main(Archive,Executable=None):
    D,E=read_pak(Archive); N=dict(names_of(D,E)); Backup={}
    for Name in MOVIES:
        Old=file_data(D,N[Name]); New=PatchSwf(Old,Name,Backup,Mask=7)
        if Name in MENU_HASHES: VerifyMenu(New,Name)
        if Name != 'OptionsGameplay.swf':
            assert b'EVOR_MENU_BG_RESOLVE_7\0' in Movie(New)
        if Name == 'MainMenu.swf':
            assert b'EvorBG\0' in Movie(New) and b'EvorGround\0' in Movie(New)
        assert PatchSwf(New,Name,Backup,Mask=7)==New
        assert Movie(PatchSwf(New,Name,Backup,True))==Movie(Old)
    assert len(Backup)==7
    with tempfile.TemporaryDirectory() as Tmp:
        Root=Path(Tmp); Patched=Root/'patched.pak'; Restored=Root/'restored.pak'
        Backup={}; assert StageArchive(Archive,Patched,Backup)
        Before=PackedEntries(Archive); After=PackedEntries(Patched)
        assert After.keys()-Before.keys()=={Alias(0,L) for L in LAYERS}
        assert {K for K in Before if Before[K]!=After[K]}==set(MOVIES)
        assert not StageArchive(Patched,Root/'unneeded.pak',Backup)
        assert StageArchive(Patched,Restored,Backup,True)
        D2,E2=read_pak(Restored); N2=dict(names_of(D2,E2))
        for Name in MOVIES: assert Movie(file_data(D2,N2[Name]))==Movie(file_data(D,N[Name]))
        print(f'Native menu classes and fourth row validated; {len(Before)-4} unrelated packed entries unchanged; restoration passed')
        
        Game=Root/'game'; Base=FindLayers(D,E); Expected={}
        for I,Pack in enumerate(PACKS,1):
            Folder=Game/'datapack'/'DLCContent'/Pack/'data'; Folder.mkdir(parents=True)
            Names=[]; Payloads=[]
            for Layer,Blob in Base.items():
                Name=f'images/MainMenu_{Layer}.png.tex'; Names.append(Name)
                if Layer=='Ground':
                    W,H = (1276,268) if I==1 else (1024,320)
                    Header=bytearray(Blob[:HEADER])
                    for Offset in (3,19,23): struct.pack_into('<HH',Header,Offset,W,H)
                    Color=0xf800 if I==1 else 0x001f
                    ABits=sum((J%2)<<(3*J) for J in range(16))
                    Block=bytes((255,0))+ABits.to_bytes(6,'little')+struct.pack('<HHI',Color,Color,0)
                    Blocks=Block*((1280//4)*(304//4) if I==1 else (W//4)*(H//4))
                    if I==2:
                        Header[28]=1
                        Blob=bytes(Header)+zlib.compress(Blocks)
                    else: Blob=bytes(Header)+Blocks+b'\0'
                    Expected[Alias(I,Layer)]=NormalizeTexture(Blob,Base[Layer])
                else:
                    Blob=Blob[:29]+bytes([Blob[29]^I])+Blob[30:]
                    Expected[Alias(I,Layer)]=Blob
                Payloads.append((name_hash(Name),0,Blob,len(Blob)))
            Table=struct.pack('<I',len(Names))+b''.join(struct.pack('<H',len(X))+X.encode() for X in Names)
            write_pak(Folder/'data_misc.pak',Payloads+[(NAME_TABLE,0,Table,len(Table))])
        All=Root/'all.pak'; Backup={}; assert StageArchive(Archive,All,Backup,Game=Game)
        DA,EA=read_pak(All); NA=dict(names_of(DA,EA))
        assert all(file_data(DA,NA[Name])==Blob for Name,Blob in Expected.items())
        for I in (1,2):
            Blob=file_data(DA,NA[Alias(I,'Ground')])
            W,H,Blocks=ReadTexture(Blob)
            assert (W,H)==(1280,304) and Blob[:HEADER]==Base['Ground'][:HEADER]
            Pixels=Decode(W,H,Blocks)
            assert min(Pixels[3::4])==0 and max(Pixels[3::4])==255
            if I==2: assert any(0<A<255 for A in Pixels[3::4])
            for P in range(0,len(Pixels),4):
                if Pixels[P+3]:
                    assert Pixels[P+(0 if I==1 else 2)]>=240
                    assert Pixels[P+1]<=8
        for Name in MENU_HASHES: VerifyMenu(file_data(DA,NA[Name]),Name)
        assert not StageArchive(All,Root/'unneeded.pak',Backup,Game=Game)
        print('All four choices and six texture aliases validated with reported Origin of Pain mismatch and resized synthetic DLC packs')
        Old=Root/'old.pak'; Upgrade=Root/'upgrade.pak'; OldBackup={}
        assert StageArchive(Archive,Old,OldBackup)
        assert StageArchive(Old,Upgrade,OldBackup,Game=Game)
        assert PackedEntries(Upgrade)==PackedEntries(All)
        assert not StageArchive(Upgrade,Root/'unneeded.pak',OldBackup,Game=Game)
        Ground=Base['Ground']
        assert NormalizeTexture(Ground,Ground)==Ground
        Header=bytearray(Ground[:HEADER])
        for Offset in (3,19,23): struct.pack_into('<HH',Header,Offset,1276,268)
        Payload=Ground[HEADER:]
        assert len(Payload)==389121
        assert NormalizeTexture(bytes(Header)+Payload,Ground)==Ground
        Header[28]=1
        assert NormalizeTexture(bytes(Header)+zlib.compress(Payload),Ground)==Ground
        Header[28]=0
        for Bad in (Payload[:-16],Payload+b'bad'):
            try: NormalizeTexture(bytes(Header)+Bad,Ground)
            except ValueError: pass
            else: raise AssertionError('Invalid storage size was accepted')
        print('Origin of Pain reported header/payload mismatch reproduced and corrected')
        for Invalid in (Ground[:7]+b'\xff'+Ground[8:], Ground[:-17]):
            try: NormalizeTexture(Invalid,Ground)
            except ValueError: pass
            else: raise AssertionError('Invalid texture was accepted')
        print('Base-only upgrade and malformed texture rejection passed')
        if Executable:
            menu_settings.CheckExecutable(Executable)
            Game=Root/'game'; Folder=Game/'datapack'; Folder.mkdir(parents=True,exist_ok=True)
            Dest=Game/'build/data/data_misc.pak'; Dest.parent.mkdir(parents=True)
            shutil.copyfile(Archive,Dest); shutil.copyfile(Executable,Folder/'trialsFMX.exe')
            (Folder/'ubiorbitapi_r2_loader.dll').write_bytes(b'old shim'); NewDll=Root/'new.dll'; NewDll.write_bytes(b'new shim')
            menu_settings.Install(Game,NewDll)
            assert (Folder/'ubiorbitapi_r2_loader.dll').read_bytes()==b'new shim'
            assert (Game/'dlc_backup'/BACKUP_NAME).exists()
            Dig=hashlib.sha256(Dest.read_bytes()).digest()
            menu_settings.Install(Game,NewDll); assert hashlib.sha256(Dest.read_bytes()).digest()==Dig
            menu_settings.Install(Game,Restore=True); assert (Folder/'ubiorbitapi_r2_loader.dll').read_bytes()==b'new shim'
            assert not (Game/'dlc_backup'/BACKUP_NAME).exists()
            print('Executable signatures and install / reinstall / restore lifecycle passed')


if __name__=='__main__':
    if len(sys.argv) not in (2,3): sys.exit('Usage: test_menu_background.py data_misc.pak [trialsFMX.exe]')
    Main(Path(sys.argv[1]),Path(sys.argv[2]) if len(sys.argv)==3 else None)
