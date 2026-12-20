static void __fastcall EditorWorldClassify(void* Track, void* Edx, void* Category)
{
    __try
    {
        void* Game = *(void**)GAME_GLOBAL;
        if (Game && Track) LoadEditorDlcCategories(Game, Track);
    }
    __except (EXCEPTION_EXECUTE_HANDLER)
    {
        shim_log("dlc editor worlds: category refresh faulted");
    }
    ((ClassifyFn)CLASSIFY_CATEGORY)(Track, Edx, Category);
}

static void* __fastcall EditorEmptyTemplate(void* String, void* Edx, const char* Name)
{
    const BYTE* Game = *(const BYTE**)GAME_GLOBAL;
    const BYTE* Track = Game ? *(const BYTE* const*)(Game + 0x30) : nullptr;
    DWORD World = Track ? *(const DWORD*)(Track + 0x5b00) : 0;
    if (World == 1) Name = "track_empty1.trk";
    else if (World == 2) Name = "track_empty2.trk";
    char Line[128];
    sprintf_s(Line, "dlc editor worlds: new track world %lu template %s", World, Name);
    shim_log(Line);
    typedef void*(__fastcall* StringCtorFn)(void*, void*, const char*);
    return ((StringCtorFn)GA(0x40c200))(String, Edx, Name);
}

static BYTE __fastcall EditorLoadUserTrack(void* Manager, void* Edx, DWORD Id)
{
    __try
    {
        load_user_track_world(Id & 0xffff, true);
    }
    __except (EXCEPTION_EXECUTE_HANDLER)
    {
        shim_log("dlc editor worlds: reopening track world faulted");
    }
    typedef BYTE(__fastcall* LoadFn)(void*, void*, DWORD);
    BYTE Result = ((LoadFn)GA(0x6660b0))(Manager, Edx, Id);
    const BYTE* Game = *(const BYTE**)GAME_GLOBAL;
    const BYTE* Track = Game ? *(const BYTE* const*)(Game + 0x30) : nullptr;
    char Line[128];
    sprintf_s(Line, "dlc editor worlds: reopen track %lu result %u world %lu", Id,
              (unsigned)Result, Track ? *(const DWORD*)(Track+0x5b00) : 0xfffffffful);
    shim_log(Line);
    return Result;
}

static void StartEditorWorlds()
{
    if (!game_file_exists("trials_revive_editor_worlds.txt")) return;
    if (game_build() != BUILD_STEAM) { shim_log("dlc editor worlds: unsupported build"); return; }
    struct Site { uintptr_t Address; unsigned char Original[5]; void* Target; };
    const Site Sites[] = {
        {0x4a78b2, {0xe8,0xf9,0x2b,0xff,0xff}, (void*)&EditorWorldClassify},
        {0x52bbf1, {0xe8,0x0a,0x06,0xee,0xff}, (void*)&EditorEmptyTemplate},
        {0x52bde3, {0xe8,0xc8,0xa2,0x13,0x00}, (void*)&EditorLoadUserTrack},
    };
    for (const Site& S : Sites)
        if (!GA(S.Address) || code_differs(GA(S.Address), S.Original, 5))
        { shim_log("dlc editor worlds: native call signature mismatch; disabled"); return; }
    unsigned Count = 0;
    for (const Site& S : Sites)
    {
        if (!patch_call(GA(S.Address), S.Original, 5, S.Target)) break;
        ++Count;
    }
    if (Count != _countof(Sites))
    {
        for (unsigned I = 0; I < Count; ++I)
        {
            BYTE* Address = (BYTE*)GA(Sites[I].Address); DWORD Old;
            if (VirtualProtect(Address, 5, PAGE_EXECUTE_READWRITE, &Old))
            {
                memcpy(Address, Sites[I].Original, 5);
                DWORD Unused; VirtualProtect(Address, 5, Old, &Unused);
                FlushInstructionCache(GetCurrentProcess(), Address, 5);
            }
        }
        shim_log("dlc editor worlds: incomplete native hook install; rolled back");
        return;
    }
    shim_log("dlc editor worlds: native templates, catalog refresh and local editor reopen enabled");
}
