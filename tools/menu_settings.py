import hashlib
import struct
import zlib
from dlc_editor_bikes import actions, action, constant_pool, tags, push, push_values
from dlc_unpack import names_of, NAME_TABLE
from dlc_events import name_hash
import menu_background as Background
from dlc_convert import write_pak
from pak import read_pak, file_data

MENU_HASHES = {
    'GameEntry.swf': '75c11e786d30cf3cd7910b10481997978ec2aba229234aa1760265408ac85f8c',
    'OptionsGameplay.swf': '2de02467439b5c1b34ae89f58299c4d8e63aa456989938843c4d174605ab3bf0',
}
SPRITE_HASH = 'bed5c75a9ad5e4779886fe4a7a139b4b56e0695abe8dfa55c31bbf4b6ffdc13f'
SITES = {
    'GameEntry.swf': dict(Buttons=0xb55, Infos=0xbfc, Setup=0xea4, Child=0x1169,
                         Apply=0x1360, Default=0x13d8, Key=0x172b,
                         Handler=0x1580, LabelStart=0x1525, LabelEnd=0x1547,
                         Template=0x14fa, Proto=1),
    'OptionsGameplay.swf': dict(Buttons=0xc56, Infos=0xcfd, Setup=0xfc8, Child=0x1299,
                              Apply=0x14d0, Default=0x1558, Key=0x190d,
                              Handler=0x1738, LabelStart=0x16c7, LabelEnd=0x16fb,
                              Template=0x169c, Proto=2),
}
BG_ROW = b'GameSetting04'
BG_SPINNER = b'spinner_menuBackground'
BG_HANDLER = b'handle_menuBackground_changed'
BG_STAMP = b'EVOR_MENU_BG_GET_'
BACKUP_NAME = 'menu_background_originals.json'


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


def Digest(Data): return hashlib.sha256(Data).hexdigest()


def P(*Values):
    return action(0x96, b''.join(b'\0'+V+b'\0' if isinstance(V, bytes) else push(V)[3:] for V in Values))


def Member(Name): return P(Name)+b'\x4e'


def This(*Names): return P(('reg',1))+b''.join(Member(N) for N in Names)


def Global(Name): return P(Name)+b'\x1c'


def Call(Obj, Name, Args=(), Pop=False):
    return b''.join(reversed(Args))+P(len(Args))+Obj+P(Name)+b'\x52'+(b'\x17' if Pop else b'')


def Translate(Key, Pop=False): return Call(Global(b'GameCode'),b'translateString',(Key,),Pop)


def Setup(Entry, Mask):
    def Make(Row, Spinner, Handler, Label, Data, Index):
        Code = P(('reg',1),Spinner)+This(b'Buttons',Row)+P(1)+Global(b'controls')+P(b'Spinner')+b'\x53\x4f'
        Code += This(Spinner)+P(b'cb_data_changed',Handler,('reg',1),2)+Global(b'controls')+P(b'Callback')+b'\x53\x4f'
        Provider = This(Spinner,b'dataProvider') if Entry else Call(This(Spinner),b'__get__dataProvider')
        Code += Call(Provider,b'bindDatas',(Data,),True)
        Code += This(b'Buttons',Row,b'GameSetting',b'textField')+P(b'text',Label)+b'\x4f'
        Code += Call(This(Spinner),b'setIndex',(Index,),True)
        return Code
    Labels = [b'Base Game',b'Origin of Pain',b'Riders of Doom',b'Random']
    Labels = [L if I==3 or Mask&(1<<I) else L+b' (N/A)' for I,L in enumerate(Labels)]
    Data = P(*reversed(Labels),4)+b'\x42'
    Code = Make(BG_ROW,BG_SPINNER,BG_HANDLER,b'MENU BACKGROUND',Data,Translate(P(BG_STAMP+str(Mask).encode()))+b'\x4a')
    return Code


def HandleKeys(Entry):
    def Key(Name):
        Obj=Global(b'InputButtons')+Member(Name)
        return Obj+Member(b'code') if Entry else Call(Obj,b'__get__code')
    def Matches(Name): return P(('reg',2))+Key(Name)+b'\x49'
    Code = b''
    for KeyName,MethodName in ((b'LEFT',b'spinUp'),(b'RIGHT',b'spinDown')):
        Cond=This(b'selectedButton')+P(3)+b'\x49'+Matches(KeyName)+b'\x10'
        Body=Call(This(BG_SPINNER),MethodName,(),True)+action(0x96,b'\x03')+b'\x3e'
        Code+=Cond+b'\x12'+action(0x9d,struct.pack('<h',len(Body)))+Body
    return Code


def PatchClass(Code, Name, Mask=1):
    if Digest(Code)!=MENU_HASHES[Name]: raise ValueError(f'{Name}: unsupported Gameplay Settings class')
    S=SITES[Name]; Entry=Name=='GameEntry.swf'
    A={O:(Op,Payload) for O,Op,Payload in actions(Code)}
    Label=Code[S['LabelStart']:S['LabelEnd']]
    assert Label[-1]==0x4f
    Op,Header=A[S['Template']]; assert Op==0x8e
    Handler=b''.join(P(('reg',S['Proto']),H)+action(0x8e,Header[:-2]+struct.pack('<H',len(Label)))+Label+b'\x4f' for H in (BG_HANDLER,))
    Apply=Translate(P(b'EVOR_MENU_BG_SET_')+Call(This(BG_SPINNER),b'getIndex')+b'\x21',True)
    Edits={S['Buttons']:Call(This(b'menuButtons'),b'push',(This(b'Buttons',BG_ROW),),True),
           S['Infos']:Call(This(b'menuInfos'),b'push',(P(b'Choose the main menu artwork. Random selects one at startup.'),),True),
           S['Setup']:Setup(Entry,Mask), S['Child']:Call(This(b'm_btnContainer'),b'AddChild',(This(BG_SPINNER),),True),
           S['Apply']:Apply, S['Default']:Call(This(BG_SPINNER),b'setIndex',(P(max(I for I in range(3) if Mask&(1<<I))),),True), S['Key']:HandleKeys(Entry), S['Handler']:Handler}
    for At,Blob in sorted(Edits.items(),reverse=True):
        Op,Payload=A[At]; End=At+(3+len(Payload) if Op>=0x80 else 1)
        Original=Code[At:End]
        New=Original+Blob if At==S['Default'] else Blob+Original
        Code=Replace(Code,At,End,New)
    Validate(Code)
    return Code


def EncodeMatrix(X,Y):
    N=max(abs(X).bit_length(),abs(Y).bit_length())+1
    Bits='00'+f'{N:05b}'+f'{X & ((1<<N)-1):0{N}b}'+f'{Y & ((1<<N)-1):0{N}b}'
    Bits+='0'*(-len(Bits)%8)
    return int(Bits,2).to_bytes(len(Bits)//8,'big')


def DecodeMatrix(B):
    Bits=''.join(f'{N:08b}' for N in B)
    assert Bits[:2]=='00'
    N=int(Bits[2:7],2)
    def Signed(S): return int(S,2)-(1<<len(S) if S[0]=='1' else 0)
    return Signed(Bits[7:7+N]),Signed(Bits[7+N:7+2*N])


def Tag(Kind, Data):
    return (struct.pack('<H',(Kind<<6)|len(Data)) if len(Data)<63 else struct.pack('<HI',(Kind<<6)|63,len(Data)))+Data


def PatchSprite(Data):
    if Digest(Data)!=SPRITE_HASH: raise ValueError('Unsupported Gameplay Settings layout sprite')
    Rows=[]
    for At,Kind,H,N in tags(Data,4):
        Payload=Data[At+H:At+H+N]
        if Kind==26 and b'GameSetting' in Payload:
            Matrix=Payload[5:Payload.index(b'GameSetting')]
            Rows.append((At,H,N,Payload,DecodeMatrix(Matrix)))
    assert len(Rows)==3
    _,_,_,P3,(X,Y)=Rows[-1]
    assert Rows[0][4][0]==Rows[1][4][0]==X
    Names=[b'GameSetting01',b'GameSetting02',b'GameSetting03',BG_ROW]
    Start=Rows[0][4][1]; Delta=1400
    Out=bytearray(Data[:Rows[0][0]])
    for I,Name in enumerate(Names):
        Depth=3+14*I
        New=P3[:1]+struct.pack('<H',Depth)+P3[3:5]+EncodeMatrix(X,Start+Delta*I)+Name+b'\0'
        Out+=Tag(26,New)
    At,H,N,_,_=Rows[-1]
    return bytes(Out)+Data[At+H+N:]


def PatchSwf(Swf,Name,Backup,Restore=False,Mask=1):
    if Swf[:3]==b'CWS': Body=Swf[:8]+zlib.decompress(Swf[8:])
    elif Swf[:3]==b'FWS': Body=Swf
    else: raise ValueError('Unknown SWF format')
    First=8+(5+4*(Body[8]>>3)+7)//8+4
    Out=bytearray(Body[:First]); Seen=set(); Last=First
    for At,Kind,H,N in tags(Body,First):
        End=At+H+N; Data=Body[At+H:End]; New=Data; Key=None
        if Kind==59:
            try: Pool=constant_pool(Data[2:])
            except ValueError: Pool=[]
            if Name in MENU_HASHES and b'OptionsGameplay' in Pool[:5]: Key='class'
            if Name in ('GameEntry.swf','MainMenu.swf','MenuManager.swf') and b'MainMenu' in Pool[:5]: Key='mainclass'
        elif Name=='OptionsGameplay.swf' and Kind==39 and b'GameSetting03\0' in Data: Key='layout'
        elif Name=='MainMenu.swf' and Kind==39 and len(Data)>=4 and struct.unpack_from('<HH',Data)==(53,2060): Key='mainlayout'
        if Key:
            if Key in Seen: raise ValueError(f'{Name}: duplicate {Key}')
            Seen.add(Key); Record=Name+':'+Key
            R=Backup.get(Record)
            if Restore:
                if R:
                    if Digest(Data)!=R['patched']: raise ValueError(f'{Name}: {Key} changed after installation')
                    New=bytes.fromhex(R['original'])
            else:
                Original=Data
                if R:
                    if Digest(Data)!=R['patched']: raise ValueError(f'{Name}: installed {Key} modified or backup stale')
                    Original=bytes.fromhex(R['original'])
                if Key=='class': New=Original[:2]+PatchClass(Original[2:],Name,Mask)
                elif Key=='layout': New=PatchSprite(Original)
                elif Key=='mainclass': New=Original[:2]+Background.PatchMainClass(Original[2:],Mask)
                else: New=Background.PatchMainSprite(Original)
                Backup[Record]={'original':Original.hex(),'patched':Digest(New)}
        Out+=Body[Last:At]
        Out+=Body[At:End] if New==Data else Tag(Kind,New)
        Last=End
    Out+=Body[Last:]
    Expected={'GameEntry.swf':{'class','mainclass'},'OptionsGameplay.swf':{'class','layout'},'MainMenu.swf':{'mainclass','mainlayout'},'MenuManager.swf':{'mainclass'}}[Name]
    if Seen!=Expected: raise ValueError(f'{Name}: expected menu tags absent: {Seen}')
    Out[4:8]=struct.pack('<I',len(Out))
    if Out==Body: return Swf
    return bytes(Out[:8])+zlib.compress(Out[8:],9) if Swf[:3]==b'CWS' else bytes(Out)


MOVIES=('GameEntry.swf','OptionsGameplay.swf','MainMenu.swf','MenuManager.swf')


def StageArchive(Source,Destination,Backup,Restore=False,Game=None):
    Data,Entries=read_pak(Source); Named=dict(names_of(Data,Entries)); Changes={}
    if len(Named)!=len(Entries)-1 or sum(E['hash']==NAME_TABLE for E in Entries)!=1:
        raise ValueError('Incomplete or duplicate native menu archive name table')
    if Restore: Mask,Aliases=1,{}
    else: Mask,Aliases=Background.Collect(Game,Data,Entries)
    for Name in MOVIES:
        E=Named[Name]; Old=file_data(Data,E); New=PatchSwf(Old,Name,Backup,Restore,Mask)
        if Old!=New: Changes[E['hash']]=New
    PreviousAliases={N:file_data(Data,E) for N,E in Named.items() if N.startswith(Background.PREFIX)}
    if not Changes and PreviousAliases==Aliases: return False
    Names=[]; Payloads=[]
    for Name,E in Named.items():
        if Name.startswith(Background.PREFIX): continue
        Names.append(Name)
        Payloads.append((E['hash'],8,zlib.compress(Changes[E['hash']],9),len(Changes[E['hash']])) if E['hash'] in Changes else
                        (E['hash'],E['method'],Data[E['offset']:E['offset']+E['packed']],E['size']))
    for Name,Blob in sorted(Aliases.items()):
        Hash=name_hash(Name)
        if Hash in {E[0] for E in Payloads}: raise ValueError(f'Menu artwork hash collision: {Name}')
        Names.append(Name); Payloads.append((Hash,8,zlib.compress(Blob,9),len(Blob)))
    Table=struct.pack('<I',len(Names))+b''.join(struct.pack('<H',len(N.encode('latin-1')))+N.encode('latin-1') for N in Names)
    Payloads.append((NAME_TABLE,0,Table,len(Table)))
    Tail=Data[max(E['offset']+E['packed'] for E in Entries):]
    write_pak(Destination,Payloads)
    with open(Destination,'ab') as F: F.write(Tail)
    D2,E2=read_pak(Destination)
    if [(E['hash'],E['method'],D2[E['offset']:E['offset']+E['packed']],E['size']) for E in E2]!=Payloads:
        raise ValueError('Gameplay Settings archive verification failed')
    if list(dict(names_of(D2,E2)))!=Names: raise ValueError('Menu archive names differ')
    for E in E2:
        if E['hash'] in Changes and file_data(D2,E)!=Changes[E['hash']]: raise ValueError('Menu verification failed')
    return True


def CheckExecutable(File):
    from pathlib import Path
    Data=Path(File).read_bytes()
    PE=struct.unpack_from('<I',Data,0x3c)[0]
    if Data[PE:PE+6]!=b'PE\0\0\x4c\x01' or struct.unpack_from('<I',Data,PE+8)[0]!=0x529d7e1b:
        raise ValueError('Unsupported game executable')
    Count=struct.unpack_from('<H',Data,PE+6)[0]
    OptionalSize=struct.unpack_from('<H',Data,PE+20)[0]
    Base=struct.unpack_from('<I',Data,PE+52)[0]
    if Base!=0x400000 or struct.unpack_from('<I',Data,PE+80)[0]!=0x1d43000:
        raise ValueError('Unsupported executable layout')
    Signature=bytes.fromhex('8b0d2ce6ee018b571c50ffd28b4008')
    Address=0x757151
    for Index in range(Count):
        _,RVA,Size,Offset=struct.unpack_from('<IIII',Data,PE+24+OptionalSize+40*Index+8)
        if Base+RVA<=Address and Address+len(Signature)<=Base+RVA+Size:
            Pos=Offset+Address-Base-RVA
            if Data[Pos:Pos+len(Signature)]==Signature: return
    raise ValueError('Native menu signature mismatch')


def Install(Game, Dll=None, Restore=False):
    from pathlib import Path
    import json, os, shutil, tempfile
    Game=Path(Game)
    Archive=Game/'build/data/data_misc.pak'
    BackupPath=Game/'dlc_backup'/BACKUP_NAME
    Destination=Game/'datapack/ubiorbitapi_r2_loader.dll'
    PreviousBackup=BackupPath.read_bytes() if BackupPath.exists() else None
    if Restore and PreviousBackup is None: return
    if not Restore:
        CheckExecutable(Game/'datapack/trialsFMX.exe')
        if Dll is None or not Path(Dll).is_file() or not Destination.is_file():
            raise ValueError('Missing built shim or installed EVO Redux shim')
    Backup=json.loads(PreviousBackup) if PreviousBackup is not None else {}
    with tempfile.TemporaryDirectory(prefix='.menu-',dir=Game) as Temp:
        Temp=Path(Temp)
        Changed=StageArchive(Archive,Temp/'menu.pak',Backup,Restore,Game)
        if Changed: shutil.copy2(Archive,Temp/'previous.pak')
        if not Restore:
            shutil.copy2(Destination,Temp/'previous.dll')
            shutil.copy2(Dll,Temp/'new.dll')
        ReplacedArchive=False; ReplacedDll=False
        try:
            if not Restore:
                BackupPath.parent.mkdir(parents=True,exist_ok=True)
                (Temp/'backup.json').write_text(json.dumps(Backup),encoding='utf-8')
                os.replace(Temp/'backup.json',BackupPath)
                os.replace(Temp/'new.dll',Destination)
                ReplacedDll=True
            if Changed:
                os.replace(Temp/'menu.pak',Archive)
                ReplacedArchive=True
            if Restore: BackupPath.unlink()
        except OSError:
            if ReplacedArchive: os.replace(Temp/'previous.pak',Archive)
            if ReplacedDll: os.replace(Temp/'previous.dll',Destination)
            if PreviousBackup is None: BackupPath.unlink(missing_ok=True)
            else: BackupPath.write_bytes(PreviousBackup)
            raise
    print('Native menu backgrounds restored.' if Restore else 'Native menu backgrounds installed.')


if __name__=='__main__':
    import argparse
    Parser=argparse.ArgumentParser()
    Commands=Parser.add_subparsers(dest='Command',required=True)
    InstallParser=Commands.add_parser('install'); InstallParser.add_argument('game'); InstallParser.add_argument('dll')
    RestoreParser=Commands.add_parser('restore'); RestoreParser.add_argument('game')
    CheckParser=Commands.add_parser('check'); CheckParser.add_argument('executable')
    Args=Parser.parse_args()
    try:
        if Args.Command=='check': CheckExecutable(Args.executable)
        else: Install(Args.game,getattr(Args,'dll',None),Args.Command=='restore')
    except (OSError,ValueError,KeyError,AssertionError,struct.error) as Error:
        Parser.exit(1,f'{Error}\n')
