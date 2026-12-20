import argparse
import lzma
from pathlib import Path
import struct


def Inspect(Data):
    if len(Data)<46 or Data[:4] not in (b'\xde\xad\xba\xbe',b'\xca\xfe\xb0\x0b'):
        raise ValueError('Not a recognized track container')
    if Data[4:8]!=b'\x04\x00\x00\x00': raise ValueError('Unsupported track version')
    Size=struct.unpack_from('<I',Data,42)[0]
    if Size>64*1024*1024: raise ValueError('Unreasonable decoded size')
    Body=lzma.LZMADecompressor(format=lzma.FORMAT_ALONE).decompress(Data[37:42]+struct.pack('<Q',Size)+Data[46:],max_length=Size+1)
    if len(Body)!=Size: raise ValueError('Track length mismatch')
    O=0
    while O+8<=len(Body):
        Tag=Body[O:O+4]; Length=int.from_bytes(Body[O+4:O+8],'big'); O+=8
        if O+Length>len(Body): raise ValueError('Invalid track chunk size')
        if Tag==b'DLC0':
            if Length<5: raise ValueError('Invalid DLC0')
            return Body[O+4],int.from_bytes(Body[O:O+4],'big')
        O+=Length
    raise ValueError('No DLC0 chunk')


if __name__=='__main__':
    P=argparse.ArgumentParser(description='Inspect the world and DLC dependencies of a saved track.');P.add_argument('track',type=Path); A=P.parse_args()
    W,M=Inspect(A.track.read_bytes())
    print(f'World: {W} ({ {0:"Base game",1:"Paine Island",2:"Big Sands"}.get(W,"unknown") })')
    print(f'DLC dependency mask: 0x{M:08x}')
