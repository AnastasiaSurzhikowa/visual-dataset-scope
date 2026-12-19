-- Visual Dataset Scope: выполнить целиком в Supabase - SQL Editor - New query - Run
-- Локальная база датасетов не меняется. Пароли хранятся только в Supabase Auth
begin;

create table if not exists public.vds_profiles (
    id uuid primary key references auth.users(id) on delete cascade,
    display_name text not null check (char_length(btrim(display_name)) between 1 and 80),
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);
create table if not exists public.vds_user_settings (
    user_id uuid primary key references auth.users(id) on delete cascade,
    settings jsonb not null default '{}'::jsonb
        check (jsonb_typeof(settings) = 'object' and octet_length(settings::text) <= 8192),
    updated_at timestamptz not null default now()
);

create or replace function public.vds_touch_updated_at()
returns trigger language plpgsql set search_path = '' as $$
begin
    new.updated_at = now();
    return new;
end;
$$;

drop trigger if exists vds_profiles_updated_at on public.vds_profiles;
create trigger vds_profiles_updated_at before update on public.vds_profiles
    for each row execute function public.vds_touch_updated_at();
drop trigger if exists vds_user_settings_updated_at on public.vds_user_settings;
create trigger vds_user_settings_updated_at before update on public.vds_user_settings
    for each row execute function public.vds_touch_updated_at();

alter table public.vds_profiles enable row level security;
alter table public.vds_user_settings enable row level security;

-- Явные разрешения, поскольку автоматический доступ к новым таблицам отключён.
revoke all on table public.vds_profiles, public.vds_user_settings from public, anon, authenticated;
grant usage on schema public to authenticated;
grant select, insert, update on table public.vds_profiles, public.vds_user_settings to authenticated;

drop policy if exists vds_profiles_select_own on public.vds_profiles;
create policy vds_profiles_select_own on public.vds_profiles for select to authenticated
    using ((select auth.uid()) = id);
drop policy if exists vds_profiles_insert_own on public.vds_profiles;
create policy vds_profiles_insert_own on public.vds_profiles for insert to authenticated
    with check ((select auth.uid()) = id);
drop policy if exists vds_profiles_update_own on public.vds_profiles;
create policy vds_profiles_update_own on public.vds_profiles for update to authenticated
    using ((select auth.uid()) = id) with check ((select auth.uid()) = id);

drop policy if exists vds_settings_select_own on public.vds_user_settings;
create policy vds_settings_select_own on public.vds_user_settings for select to authenticated
    using ((select auth.uid()) = user_id);
drop policy if exists vds_settings_insert_own on public.vds_user_settings;
create policy vds_settings_insert_own on public.vds_user_settings for insert to authenticated
    with check ((select auth.uid()) = user_id);
drop policy if exists vds_settings_update_own on public.vds_user_settings;
create policy vds_settings_update_own on public.vds_user_settings for update to authenticated
    using ((select auth.uid()) = user_id) with check ((select auth.uid()) = user_id);

commit;
