import sys
import tempfile
import shutil
from pathlib import Path
import zlib
import itertools
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import dlc_editor_worlds as W


def Class(Swf):
    Body = Swf[:8] + zlib.decompress(Swf[8:]) if Swf[:3] == b'CWS' else Swf
    First = 8 + (5 + 4 * (Body[8] >> 3) + 7) // 8 + 4
    for Pos, Tag, H, N in W.tags(Body, First):
        if Tag != 59:
            continue
        Code = Body[Pos+H+2:Pos+H+N]
        try:
            Pool = W.constant_pool(Code)
        except ValueError:
            continue
        if b'EditorUIPC' in Pool[:4]:
            return Code
    raise AssertionError('EditorUIPC class missing')


def Gate(Code, Receive, Picker):


    Start, End = W.Method(Code, b'onKeyDown')
    Pool = W.constant_pool(Code)
    Stack = []
    This = {b'receiveKeyPresses': Receive, b'worldSelectorOn': Picker}
    for _, Op, Payload in W.actions(Code, Start, End):
        if Op == 0x96:
            for Value in W.DecodePush(Payload, Pool):
                Stack.append(This if Value == (4, 1) else Value)
        elif Op == 0x4e:
            Name = Stack.pop()
            Stack.append(Stack.pop()[Name])
        elif Op == 0x11:
            B = Stack.pop()
            A = Stack.pop()
            Stack.append(bool(A or B))
        elif Op == 0x4c:
            assert len(Stack) == 1
            return Stack[0]
        else:
            raise AssertionError(f'Unexpected gate opcode {Op:x}')
    raise AssertionError('No input gate')


def Read(Pathname):
    Data, Entries = W.read_pak(Pathname)
    Named = dict(W.names_of(Data, Entries))
    Raw = {E['hash']: (E['method'], E['size'], Data[E['offset']:E['offset']+E['packed']]) for E in Entries}
    return {Name: W.file_data(Data, Named[Name]) for Name in W.MENUS}, Raw, {Name:Named[Name]['hash'] for Name in W.MENUS}


def Test(Pathname, Upgrade=False):
    with tempfile.TemporaryDirectory() as Tmp:
        Copy = Path(Tmp) / 'data_misc.pak'
        shutil.copy2(Pathname, Copy)
        Old, OldRaw, Hashes = Read(Copy)
        assert W.PatchArchive(Copy)
        New, NewRaw, _ = Read(Copy)
        Changed = {H for H in OldRaw if OldRaw[H] != NewRaw[H]}
        assert Changed == set(Hashes.values())
        assert set(OldRaw) == set(NewRaw)
        for Name in W.MENUS:
            Before, After = Class(Old[Name]), Class(New[Name])
            W.Validate(After)
            for Receive, Picker in itertools.product([False, True], repeat=2):
                assert Gate(Before, Receive, Picker) == Receive
                assert Gate(After, Receive, Picker) == (Receive or Picker)
            assert W.PatchController(After) == After
            if Upgrade:
                assert After == W.PatchController(Before)

                for M in (b'showWorldSelector', b'hideWorldSelector', b'handle_world_click', b'worldLoadFinished', b'_StartWorldLoading', b'handle_world_focus_changed'):
                    A, B = W.Method(Before, M); C, D = W.Method(After, M)
                    assert Before[A:B] == After[C:D], (Name, M)
        assert not W.PatchArchive(Copy)
        print(f'{Pathname}: all four movies validated; {len(OldRaw)-len(Changed)} unrelated archive entries unchanged; repeat patch no-op')


if __name__ == '__main__':
    Test(Path(sys.argv[1]), '--upgrade' in sys.argv[2:])
