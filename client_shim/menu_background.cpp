#include "game_build.h"
#include <cstddef>
#include <cstring>
#include <cwchar>

void shim_log(const char* Message);

namespace {

constexpr wchar_t SettingsFile[]=L"trials_revive_menu_settings.ini";
bool GamePath(wchar_t* Path, const wchar_t* Name) {
    DWORD Length = GetModuleFileNameW(nullptr, Path, MAX_PATH);
    if (!Length || Length >= MAX_PATH) return false;
    wchar_t* Separator = wcsrchr(Path, L'\\');
    if (!Separator) return false;
    size_t Prefix = size_t(Separator - Path) + 1;
    if (Prefix + wcslen(Name) >= MAX_PATH) return false;
    return wcscpy_s(Path + Prefix, MAX_PATH - Prefix, Name) == 0;
}

struct MenuText {
    uintptr_t Table;
    unsigned short Capacity, Length;
    const char* Text;
    unsigned short Flags, Pad;
};
static_assert(offsetof(MenuText,Text)==8,"native string layout");
MenuText BackgroundTexts[]={{0xd28f98,1,1,"0",0,0},{0xd28f98,1,1,"1",0,0},
                            {0xd28f98,1,1,"2",0,0},{0xd28f98,1,1,"3",0,0}};
volatile LONG MenuBackgroundSetting=2;
volatile LONG RandomMenuBackground=-1;
constexpr char MenuBackgroundGet[]="EVOR_MENU_BG_GET_";
constexpr char MenuBackgroundSet[]="EVOR_MENU_BG_SET_";
constexpr char MenuBackgroundResolve[]="EVOR_MENU_BG_RESOLVE_";

unsigned BackgroundChoice() {
    const LONG Value=InterlockedCompareExchange(&MenuBackgroundSetting,0,0);
    return Value>=0 && Value<=3?static_cast<unsigned>(Value):2u;
}
void ApplyMenuBackground(unsigned Value) {
    if (Value>3) return;
    const LONG Before=InterlockedExchange(&MenuBackgroundSetting,static_cast<LONG>(Value));
    if (Before!=static_cast<LONG>(Value)) InterlockedExchange(&RandomMenuBackground,-1);
    wchar_t Path[MAX_PATH];
    const wchar_t Text[]={static_cast<wchar_t>(L'0'+Value),0};
    if (!GamePath(Path,SettingsFile) || !WritePrivateProfileStringW(L"Menu",L"Background",Text,Path))
        shim_log("menu background: preference could not be saved; session setting applied");
}
unsigned AvailableBackgroundChoice(unsigned Choice, unsigned Mask) {
    Mask=(Mask&7u)|1u;
    if (Choice==3 || (Choice<3 && (Mask&(1u<<Choice)))) return Choice;
    for (int I=2;I>=0;--I) if (Mask&(1u<<I)) return static_cast<unsigned>(I);
    return 0;
}
unsigned ResolveMenuBackground(unsigned Mask) {
    Mask=(Mask&7u)|1u;
    const unsigned Choice=AvailableBackgroundChoice(BackgroundChoice(),Mask);
    if (Choice<3 && (Mask&(1u<<Choice))) return Choice;
    if (Choice==3) {
        const LONG Cached=InterlockedCompareExchange(&RandomMenuBackground,0,0);
        if (Cached>=0 && Cached<3 && (Mask&(1u<<Cached))) return static_cast<unsigned>(Cached);
        unsigned Options[3],Count=0;
        for (unsigned I=0;I<3;++I) if (Mask&(1u<<I)) Options[Count++]=I;
        LARGE_INTEGER Counter{}; QueryPerformanceCounter(&Counter);
        const unsigned Selected=Options[(static_cast<unsigned long long>(Counter.QuadPart)^GetTickCount()^GetCurrentProcessId())%Count];
        InterlockedExchange(&RandomMenuBackground,static_cast<LONG>(Selected));
        return Selected;
    }
    for (int I=2;I>=0;--I) if (Mask&(1u<<I)) return static_cast<unsigned>(I);
    return 0;
}

uintptr_t MenuTranslateContinue=0x75715d;
using NativeTextFn=void* (__thiscall*)(void*,const char*);

void* __fastcall MenuTranslate(void* Self,void** Table,const char* Key) {
    if (Key) {
        if (!strncmp(Key,MenuBackgroundGet,sizeof(MenuBackgroundGet)-1)) {
            const char* Value=Key+sizeof(MenuBackgroundGet)-1;
            if (Value[0]>='1' && Value[0]<='7' && !Value[1]) return &BackgroundTexts[AvailableBackgroundChoice(BackgroundChoice(),static_cast<unsigned>(Value[0]-'0'))];
        }
        if (!strncmp(Key,MenuBackgroundSet,sizeof(MenuBackgroundSet)-1)) {
            const char* Value=Key+sizeof(MenuBackgroundSet)-1;
            if (Value[0]>='0' && Value[0]<='3' && !Value[1]) ApplyMenuBackground(static_cast<unsigned>(Value[0]-'0'));
            return &BackgroundTexts[BackgroundChoice()];
        }
        if (!strncmp(Key,MenuBackgroundResolve,sizeof(MenuBackgroundResolve)-1)) {
            const char* Value=Key+sizeof(MenuBackgroundResolve)-1;
            if (Value[0]>='1' && Value[0]<='7' && !Value[1]) return &BackgroundTexts[ResolveMenuBackground(static_cast<unsigned>(Value[0]-'0'))];
        }
    }
    return reinterpret_cast<NativeTextFn>(Table[7])(Self,Key);
}

__declspec(naked) void MenuTranslateHook() {
    __asm {
        mov edx, edi
        push eax
        call MenuTranslate
        jmp dword ptr [MenuTranslateContinue]
    }
}

bool PatchRelative(uintptr_t Address, unsigned char Opcode, void* Target, size_t Size) {
    unsigned char Bytes[8]={0x90,0x90,0x90,0x90,0x90,0x90,0x90,0x90};
    Bytes[0]=Opcode; uint32_t Relative=uint32_t(reinterpret_cast<uintptr_t>(Target)-(Address+5)); memcpy(Bytes+1,&Relative,4);
    DWORD Old=0,Ignored=0;
    if (!VirtualProtect(reinterpret_cast<void*>(Address),Size,PAGE_EXECUTE_READWRITE,&Old)) return false;
    memcpy(reinterpret_cast<void*>(Address),Bytes,Size);
    FlushInstructionCache(GetCurrentProcess(),reinterpret_cast<void*>(Address),Size);
    VirtualProtect(reinterpret_cast<void*>(Address),Size,Old,&Ignored);
    return true;
}

}

void start_menu_background() {
    if (game_build()!=BUILD_STEAM) return;
    const unsigned char Binding[]={0x8b,0x0d,0x2c,0xe6,0xee,0x01,0x8b,0x57,0x1c,0x50,0xff,0xd2,0x8b,0x40,0x08};
    if (code_differs(0x757151,Binding,sizeof Binding)) return;
    wchar_t Path[MAX_PATH];
    if (GamePath(Path,SettingsFile)) {
        const unsigned Value=GetPrivateProfileIntW(L"Menu",L"Background",2,Path);
        InterlockedExchange(&MenuBackgroundSetting,Value<=3?static_cast<LONG>(Value):2);
    }
    if (PatchRelative(0x757157,0xe9,reinterpret_cast<void*>(&MenuTranslateHook),6))
        shim_log("menu background: native menu bridge installed");
}
