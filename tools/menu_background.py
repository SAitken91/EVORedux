import hashlib
from pathlib import Path
import struct
import zlib
from dlc_editor_bikes import tags, constant_pool, actions
from dlc_events import name_hash
from dlc_unpack import names_of, NAME_TABLE
from pak import read_pak, file_data
from menu_texture import NormalizeTexture

PREFIX = 'images/evor_menu_background/'
LAYERS = ('BG', 'Ground')
PACKS = ('OriginofPain', 'RidersofDoom')
MAIN_HASHES = {
    '320ac4801636034b737f988ddef5d2e061f94f6c2cd74aa5697b5df944a46a50',
    '7bf2ba9acd539822485d3b8a9bb707519506e5588f20ceeb5c3d6106e67426da',
}


def Alias(Index, Layer):
    return f'{PREFIX}{Index}_{Layer}.png.tex'


def FindLayers(Data, Entries):
    Named = names_of(Data, Entries)
    Result = {}
    for Layer in LAYERS:
        Wanted = f'images/MainMenu_{Layer}.png.tex'.lower()
        Matches = [E for N,E in Named if N.replace('\\','/').lower()==Wanted or N.replace('\\','/').lower().endswith('/'+Wanted)]
        if not Matches:
            Matches = [E for E in Entries if E['hash']==name_hash(Wanted)]
        if len(Matches)>1:
            raise ValueError(f'Ambiguous main menu {Layer} asset')
        if not Matches:
            continue
        Payload = file_data(Data, Matches[0], decode_xmem=True)
        if len(Payload)<30 or Payload[:3]!=b'T5X':
            raise ValueError(f'Unsupported main menu texture: {Layer}')
        W,H = struct.unpack_from('<HH',Payload,3)
        if not (0<W<=4096 and 0<H<=4096):
            raise ValueError(f'Invalid main menu texture dimensions: {Layer}')
        Result[Layer] = Payload
    return Result


def Collect(Game, Data, Entries):
    Base = FindLayers(Data, Entries)
    if set(Base)!=set(LAYERS):
        raise ValueError('Original PC main menu artwork missing')
    Variants = {0: Base}
    if Game is not None:
        for Index, Pack in enumerate(PACKS,1):
            Root = Path(Game)/'datapack'/'DLCContent'/Pack/'data'
            if not Root.is_dir():
                continue
            Assets = {}
            try:
                # Converted DLC archives retain the original names or hashes.
                for Name in ('data_misc.pak','data_tex.pak','data.pak'):
                    Pathname = Root/Name
                    if not Pathname.is_file(): continue
                    D,E = read_pak(Pathname)
                    for Layer, Payload in FindLayers(D,E).items():
                        Assets.setdefault(Layer, Payload)
                    if set(Assets)==set(LAYERS): break
                if 'BG' not in Assets:
                    raise ValueError('main menu artwork not found')
                # An omitted ground means the pack leaves that shared base layer unchanged.
                for Layer in LAYERS:
                    Assets.setdefault(Layer, Base[Layer])
                    Source = Assets[Layer]
                    try:
                        Assets[Layer] = NormalizeTexture(Source, Base[Layer])
                    except ValueError as Error:
                        raise ValueError(f'{Layer}: {Error}') from Error
                    if Assets[Layer] != Source:
                        SW,SH,F = struct.unpack_from('<HHB',Source,3)
                        TW,TH = struct.unpack_from('<HH',Base[Layer],3)
                        print(f'{Pack}: {Layer} {SW}x{SH} (0x{F:02x}) normalized to {TW}x{TH} DXT5')
            except (OSError, ValueError, struct.error, zlib.error) as Error:
                print(f'{Pack}: {Error}; option unavailable')
                continue
            Variants[Index]=Assets
    Mask = sum(1<<I for I in Variants)
    Aliases = {Alias(I,L):V for I,Layers in Variants.items() for L,V in Layers.items()}
    print('Main menu backgrounds available: '+', '.join(('Base Game','Origin of Pain','Riders of Doom')[I] for I in Variants))
    return Mask, Aliases


def PatchMainClass(Code, Mask):
    from menu_settings import P, This, Call, Translate, Digest, Method, Replace, Validate
    if Digest(Code) not in MAIN_HASHES: raise ValueError('Unsupported native MainMenu class')
    # Use the native loadMovie path already used for the game's slideshow. Only
    # the two background layers are replaced; all original animated riders,
    # artwork transforms, logo, menu controls and fades remain in their timeline.
    BG = This(b'MainMenuBG')
    Theme = b'EvorMenuTheme'
    Resolve = Translate(P(f'EVOR_MENU_BG_RESOLVE_{Mask}'.encode()))
    # Store the desired value on the existing parent clip; reject nonnumeric /
    # unrecognized responses so a missing DLL bridge cannot unload the stock art.
    CodeToRun = BG+P(b'EvorDesiredTheme')+Resolve+b'\x4f'
    Desired = BG+P(b'EvorDesiredTheme')+b'\x4e'
    Current = BG+P(Theme)+b'\x4e'
    Body = b''
    from dlc_editor_bikes import action
    for Index in range(3):
        if not Mask & (1<<Index): continue
        Load = b''
        for Layer in LAYERS:
            Obj = This(b'MainMenuBG',('Evor'+Layer).encode())
            Load += Call(Obj,b'loadMovie',(P(Alias(Index,Layer)[:-4].encode()),),True)
        Load += BG+P(Theme,str(Index).encode())+b'\x4f'
        Cond = Desired+P(str(Index).encode())+b'\x49'+Current+Desired+b'\x49\x12\x10'
        Body += Cond+b'\x12'+action(0x9d,struct.pack('<h',len(Load)))+Load
    CodeToRun += Body
    for Start in sorted((Method(Code,b'transitionIn')[0],Method(Code,b'transtitionBackIn')[0]),reverse=True):
        A=actions(Code,Start)[0]; End=Start+(3+len(A[2]) if A[1]>=0x80 else 1)
        Code=Replace(Code,Start,End,CodeToRun+Code[Start:End])
    Validate(Code)
    return Code


def PatchMainSprite(Data):
    from menu_settings import Tag
    if struct.unpack_from('<HH',Data)!=(53,2060): raise ValueError('Unexpected animated MainMenuBG sprite')
    Out=bytearray(Data[:4]); Seen=set(); Last=4
    for At,Kind,H,N in tags(Data,4):
        End=At+H+N; P=Data[At+H:End]
        Out+=Data[Last:At]
        if Kind==26 and len(P)>=5 and P[0]&2:
            Depth,Character=struct.unpack_from('<HH',P,1)
            if Depth in (1,3):
                Layer='BG' if Depth==1 else 'Ground'
                if Layer in Seen or P[0]!=0x0e or Character!=(42 if Depth==1 else 44):
                    raise ValueError('Unexpected main menu artwork placement')
                Seen.add(Layer)
                P=bytes([P[0]|0x20])+P[1:]+('Evor'+Layer).encode()+b'\0'
                Out+=Tag(Kind,P)
                Last=End; continue
        Out+=Data[At:End]; Last=End
    Out+=Data[Last:]
    if Seen!=set(LAYERS): raise ValueError('Missing main menu artwork layers')
    return bytes(Out)
