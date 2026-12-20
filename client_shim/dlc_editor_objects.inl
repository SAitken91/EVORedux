static bool EditorCatalogHasCategory(const BYTE* Track, DWORD Category)
{
    const DWORD Capacity = *(const DWORD*)(Track + 0x5664);
    const BYTE* Table = *(const BYTE* const*)(Track + 0x5668);
    if (!Table || !Capacity || Capacity > 65536 || (Capacity & (Capacity - 1))) return false;
    for (DWORD Index = 0; Index < Capacity; ++Index)
    {
        const BYTE* Entry = Table + Index * 12;
        if (Entry[8] == 2 && *(const DWORD*)Entry == Category * 1000) return true;
    }
    return false;
}

static void LoadEditorDlcCategories(void* Game, void* Track)
{
    if (!game_file_exists("trials_revive_editor_objects.txt")) return;
    if (game_build() != BUILD_STEAM)
    {
        shim_log("dlc editor: object catalog disabled on unverified game build");
        return;
    }
    const uintptr_t Load = GA(0x496da0);
    const unsigned char Expected[] = {0x6a,0xff,0x68,0x34,0x3a,0xcd,0x00,0x64,0xa1,0x00,0x00,0x00,0x00,0x50};
    if (!Load || memcmp((const void*)Load, Expected, sizeof Expected))
    {
        shim_log("dlc editor: category loader signature mismatch; skipped");
        return;
    }
    BYTE* Catalog = (BYTE*)Track;
    BYTE* Manager = *(BYTE**)((BYTE*)Game + 0x9c);
    if (!Manager) return;
    const DWORD Count = *(DWORD*)(Manager + 0x34);
    const BYTE* Packs = *(BYTE**)(Manager + 0x3c);
    if (!Packs || Count > 256) return;
    bool Installed[3] = {};
    for (DWORD Index = 0; Index < Count; ++Index)
    {
        DWORD Pack = *(const DWORD*)(Packs + Index * 0x18 + 0x0c);
        if (Pack == 1 || Pack == 2) Installed[Pack] = true;
    }
    typedef void(__fastcall* LoadCategoryFn)(void*, void*, DWORD);
    for (DWORD Pack = 1; Pack <= 2; ++Pack)
    {
        if (!Installed[Pack]) continue;
        const DWORD Category = Pack == 1 ? 13 : 15;
        if (EditorCatalogHasCategory(Catalog, Category)) continue;
        ((LoadCategoryFn)Load)(Track, nullptr, Pack);
        char Message[128];
        sprintf_s(Message, "dlc editor: pack %lu category %lu %s", Pack, Category,
                  EditorCatalogHasCategory(Catalog, Category) ? "registered" : "not found after load");
        shim_log(Message);
    }
}
