import struct
import zlib
from functools import lru_cache

HEADER = 29
DXT5 = 14


def BlockSize(W,H):
    return ((W+3)//4)*((H+3)//4)*16


def ReadTexture(Data, NativeSize=None):
    if len(Data) < HEADER or Data[:3] != b'T5X':
        raise ValueError('unsupported T5X texture header')
    W, H, Format = struct.unpack_from('<HHB', Data, 3)
    if not (0 < W <= 4096 and 0 < H <= 4096):
        raise ValueError(f'invalid texture dimensions {W}x{H}')
    if Format != DXT5 or Data[8:10] != b'\x01\x01':
        raise ValueError(f'unsupported texture layout {W}x{H}, format 0x{Format:02x}, flags {Data[8:10].hex()}')
    Sizes = [(W,H)]
    for Offset in (19,23):
        Dimensions = struct.unpack_from('<HH', Data, Offset)
        if all(0 < V <= 4096 for V in Dimensions) and Dimensions not in Sizes:
            Sizes.append(Dimensions)
    if NativeSize is not None and NativeSize not in Sizes:
        Sizes.append(NativeSize)
    Lengths = {BlockSize(*Dimensions) for Dimensions in Sizes}
    Limit = max(Lengths)
    if Data[28] == 0:
        Blocks = Data[HEADER:]
    elif Data[28] == 1:
        try:
            Decoder = zlib.decompressobj()
            Blocks = Decoder.decompress(Data[HEADER:], Limit+2)
            if not Decoder.eof or Decoder.unused_data or Decoder.unconsumed_tail:
                raise ValueError('invalid compressed texture payload')
        except zlib.error:
            from dlc_convert import find_xmem_payload
            from xmem import xmem_decompress
            if find_xmem_payload(Data) != 28 or struct.unpack_from('<I', Data, HEADER)[0] not in Lengths | {N+1 for N in Lengths}:
                raise ValueError('unrecognized compressed texture payload')
            Blocks = xmem_decompress(Data[HEADER:])
    else:
        raise ValueError(f'unsupported texture compression flag {Data[28]}')
    if len(Blocks)-1 in Lengths and Blocks[-1] == 0:
        Blocks = Blocks[:-1]
    Matches = [Dimensions for Dimensions in Sizes if BlockSize(*Dimensions)==len(Blocks)]
    if (W,H) in Matches:
        return W,H,Blocks
    if len(Matches)==1:
        SW,SH = Matches[0]
        print(f'DXT5 storage dimensions {SW}x{SH} inferred from {len(Blocks)} bytes (header {W}x{H})')
        return SW,SH,Blocks
    if Matches:
        raise ValueError(f'ambiguous DXT5 storage dimensions for {W}x{H}: {Matches}')
    raise ValueError(f'invalid DXT5 payload for {W}x{H}: {len(Blocks)} bytes, expected {BlockSize(W,H)}')


def RGB565(Value):
    return ((Value >> 11)*255//31, ((Value >> 5)&63)*255//63, (Value&31)*255//31)


def Quantize(Color):
    R, G, B = Color
    return ((R*31+127)//255)<<11 | ((G*63+127)//255)<<5 | ((B*31+127)//255)


def Colors(A, B):
    A, B = RGB565(A), RGB565(B)
    return A, B, tuple((2*X+Y)//3 for X,Y in zip(A,B)), tuple((X+2*Y)//3 for X,Y in zip(A,B))


def Alphas(A, B):
    if A > B:
        return (A,B)+tuple(((7-I)*A+I*B)//7 for I in range(1,7))
    return (A,B)+tuple(((5-I)*A+I*B)//5 for I in range(1,5))+(0,255)


@lru_cache(maxsize=8192)
def DecodeBlock(Block):
    Alpha = Alphas(Block[0],Block[1])
    ABits = int.from_bytes(Block[2:8], 'little')
    A,B,CBits = struct.unpack_from('<HHI',Block,8)
    Color = Colors(A,B)
    return b''.join(bytes(Color[(CBits>>(2*I))&3]+(Alpha[(ABits>>(3*I))&7],)) for I in range(16))


def Decode(W,H,Blocks):
    Pixels = bytearray(W*H*4)
    Stride = W*4
    Offset = 0
    for Y in range(0,H,4):
        for X in range(0,W,4):
            Block = DecodeBlock(Blocks[Offset:Offset+16])
            Offset += 16
            Count = min(4,W-X)*4
            for Row in range(min(4,H-Y)):
                Start = (Y+Row)*Stride+X*4
                Pixels[Start:Start+Count] = Block[Row*16:Row*16+Count]
    return Pixels


def Coordinates(Source,Target):
    Result = []
    for I in range(Target):
        Pos = max(0,min((Source-1)*256, ((2*I+1)*Source*128)//Target-128))
        Low, Fraction = divmod(Pos,256)
        Result.append((Low,min(Low+1,Source-1),256-Fraction,Fraction))
    return Result


def Resize(Pixels,W,H,TW,TH):
    if (W,H) == (TW,TH): return Pixels
    XMap = Coordinates(W,TW)
    YMap = Coordinates(H,TH)
    Result = bytearray(TW*TH*4)
    D = 0
    for Y0,Y1,WY0,WY1 in YMap:
        for X0,X1,WX0,WX1 in XMap:
            Samples = (((Y0*W+X0)*4,WY0*WX0),((Y0*W+X1)*4,WY0*WX1),
                       ((Y1*W+X0)*4,WY1*WX0),((Y1*W+X1)*4,WY1*WX1))
            R=G=B=A=0
            for P, Weight in Samples:
                AW = Pixels[P+3]*Weight
                A += AW
                R += Pixels[P]*AW
                G += Pixels[P+1]*AW
                B += Pixels[P+2]*AW
            if A:
                Result[D:D+4] = bytes(((R+A//2)//A,(G+A//2)//A,(B+A//2)//A,(A+32768)//65536))
            D += 4
    return Result


def Distance(A,B):
    return (A[0]-B[0])**2+(A[1]-B[1])**2+(A[2]-B[2])**2


@lru_cache(maxsize=8192)
def EncodeBlock(Block):
    Pixels = [tuple(Block[I:I+4]) for I in range(0,64,4)]
    Alpha = [P[3] for P in Pixels]
    A,B = max(Alpha),min(Alpha)
    if A == B:
        ABits = 0
    else:
        LUT = Alphas(A,B)
        ABits = sum(min(range(8),key=lambda J:abs(V-LUT[J]))<<(3*I) for I,V in enumerate(Alpha))
    Visible = [P[:3] for P in Pixels if P[3]] or [(0,0,0)]
    Mean = tuple(sum(P[J] for P in Visible)//len(Visible) for J in range(3))
    C0 = max(Visible,key=lambda P:Distance(P,Mean))
    C1 = max(Visible,key=lambda P:Distance(P,C0))
    C0,C1 = sorted((Quantize(C0),Quantize(C1)),reverse=True)
    LUT = Colors(C0,C1)
    CBits = sum(min(range(4),key=lambda J:Distance(P,LUT[J]))<<(2*I) for I,P in enumerate(Pixels) if P[3])
    return bytes((A,B))+ABits.to_bytes(6,'little')+struct.pack('<HHI',C0,C1,CBits)


def Encode(W,H,Pixels):
    Result = bytearray()
    for Y in range(0,H,4):
        for X in range(0,W,4):
            Block = bytearray()
            for DY in range(4):
                for DX in range(4):
                    P = (min(Y+DY,H-1)*W+min(X+DX,W-1))*4
                    Block.extend(Pixels[P:P+4])
            Result.extend(EncodeBlock(bytes(Block)))
    return bytes(Result)


def NormalizeTexture(Source,Native):
    TW,TH,_ = ReadTexture(Native)
    SW,SH,Blocks = ReadTexture(Source, (TW,TH))
    if Native[28] != 0:
        raise ValueError('unexpected compressed native texture template')
    if (SW,SH) != (TW,TH):
        Blocks = Encode(TW,TH,Resize(Decode(SW,SH,Blocks),SW,SH,TW,TH))
    Trailer = Native[HEADER+((TW+3)//4)*((TH+3)//4)*16:]
    return Native[:HEADER]+Blocks+Trailer
