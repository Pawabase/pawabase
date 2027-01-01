// Choosing a repository on GitHub: connect an account once, pick what to deploy from, and see what was found there before going on.
import { useEffect, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { fn } from "@/app/cloud/pawabase";
import { Icon } from "@/shared/components/icons";
import { Button, cn, ErrorNote, Input, MenuItem, Popover, SearchInput, Select, Skeleton, useToast } from "@/shared/components/ui";

/** The window that comes back from GitHub says so here; the page that opened it listens. */
export const CHANNEL = "pawabase.github";

export function GithubMark({ size = 15, className }) {
  return (
    <svg viewBox="0 0 16 16" width={size} height={size} aria-hidden="true" className={cn("shrink-0", className)}>
      <path fill="currentColor" d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82.64-.18 1.32-.27 2-.27.68 0 1.36.09 2 .27 1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15.46.55.38A8.013 8.013 0 0 0 16 8c0-4.42-3.58-8-8-8z" />
    </svg>
  );
}

/** Someone's connection to GitHub, and the windows that make it. */
export function useGithub() {
  const client = useQueryClient();
  const toast = useToast();
  const account = useQuery({ queryKey: ["github"], queryFn: () => fn("github.account"), staleTime: 60_000 });
  const connected = !!account.data?.account;
  const repos = useQuery({ queryKey: ["github", "repos"], queryFn: () => fn("github.repos"), enabled: connected, staleTime: 30_000 });
  const waiting = useRef(false);
  useEffect(() => {
    const again = () => client.invalidateQueries({ queryKey: ["github"] });
    const channel = typeof BroadcastChannel === "undefined" ? null : new BroadcastChannel(CHANNEL);
    if (channel) channel.onmessage = again;
    // GitHub does not send people back after they only changed which repositories we may read.
    const focus = () => { if (waiting.current) { waiting.current = false; again(); } };
    window.addEventListener("focus", focus);
    return () => { channel?.close(); window.removeEventListener("focus", focus); };
  }, [client]);
  const open = async (where) => {
    // Opened before asking for the address: later, a browser takes it for a pop-up and blocks it.
    const page = window.open("", "pawabase-github", "width=1020,height=760");
    try {
      const address = (await fn("github.start"))[where];
      waiting.current = true;
      if (page) page.location.href = address; else window.location.href = address;
    } catch (error) {
      page?.close();
      toast(error.message, "error");
    }
  };
  const signedOut = repos.error?.code === "github_signed_out";
  return { offered: account.data?.offered === true, loading: account.isPending, account: signedOut ? null : account.data?.account, repos, connect: () => open("authorize"), install: () => open("install") };
}

/** The first line of what was found: "2 functions and 1 migration". */
export function foundText(look) {
  const many = (n, what) => `${n} ${what}${n === 1 ? "" : "s"}`;
  const parts = [look.functions.length && many(look.functions.length, "function"), look.migrations.length && many(look.migrations.length, "migration")].filter(Boolean);
  return parts.length ? `${parts.join(" and ")} found` : null;
}

function RepoMenu({ repos, accounts, value, onChange, onInstall, none }) {
  const [words, setWords] = useState("");
  const shown = repos.filter((r) => r.name.toLowerCase().includes(words.trim().toLowerCase()));
  return (
    <Popover label="Repository" width={380} maxHeight={360} className="w-full min-w-0" trigger={(props) => (
      <button {...props} type="button" aria-label="Repository" className="flex h-control w-full min-w-0 items-center gap-2 rounded-control border border-line bg-surface px-2.5 text-left text-ui transition-colors hover:border-line-hover aria-expanded:border-brand aria-expanded:ring-3 aria-expanded:ring-brand/15">
        <GithubMark className={value ? "text-fg" : "text-muted"} />
        <span className={cn("min-w-0 flex-1 truncate", !value && "text-muted")}>{value?.name || "Choose a repository"}</span>
        <Icon name="chevronDown" size={14} className="text-muted" />
      </button>
    )}>
      {({ close }) => (
        <div className="flex min-h-0 flex-col">
          {repos.length > 6 && <div className="p-1.5 pb-0"><SearchInput autoFocus value={words} onChange={(e) => setWords(e.target.value)} placeholder="Search repositories" /></div>}
          <div className="flex min-h-0 flex-1 flex-col gap-px overflow-y-auto p-1.5" role="listbox" aria-label="Repositories">
            {none && value && <MenuItem role="option" onClick={() => { close(); onChange(null); }}><span className="text-muted">No repository</span></MenuItem>}
            {shown.map((repo) => (
              <MenuItem key={repo.id} role="option" aria-selected={repo.id === value?.id} disabled={!repo.may_connect} title={repo.may_connect ? undefined : "You cannot push to this repository"} onClick={() => { close(); onChange(repo); }}>
                <span className="min-w-0 flex-1 truncate">{repo.name}</span>
                {repo.private && <Icon name="lock" size={13} />}
                {repo.id === value?.id && <Icon name="check" size={14} />}
              </MenuItem>
            ))}
            {!shown.length && <p className="px-2 py-3 text-ui text-muted">{repos.length ? "No repository has that name." : accounts.length ? "No repositories yet." : "Pawabase cannot see any repository yet."}</p>}
          </div>
          <div className="border-t border-line p-1.5"><MenuItem onClick={() => { close(); onInstall(); }}><Icon name="plus" />Add repositories on GitHub</MenuItem></div>
        </div>
      )}
    </Popover>
  );
}

/**
 * Repository, branch and folder. `value` is null or `{ repo, name, branch, folder }`, and `ready` once it was looked at and can be
 * deployed from. `when` says when the first deployment is. A folder that was not typed is found: `pawabase/` when there is one, or the top.
 */
export function RepositoryPicker({ github, value, onChange, none = true, when = "now" }) {
  const { repos } = github;
  const list = repos.data?.repos || [];
  const chosen = value && (list.find((r) => r.id === value.repo) || { id: value.repo, name: value.name });
  const [folder, setFolder] = useState(value?.folder ?? "");
  const branches = useQuery({ queryKey: ["github", "branches", value?.repo], queryFn: () => fn("github.branches", { repo: value.repo }), enabled: !!value, staleTime: 60_000 });
  const look = useQuery({
    queryKey: ["github", "look", value?.repo, value?.branch, value?.folder ?? null],
    queryFn: () => fn("github.look", { repo: value.repo, branch: value.branch, ...(value.folder == null ? {} : { folder: value.folder }) }),
    enabled: !!value, staleTime: 30_000, retry: false,
  });
  const ready = !!look.data && !look.isFetching;
  useEffect(() => {
    if (!value) return;
    if (look.data && value.folder == null) setFolder(look.data.folder);
    if (!!value.ready !== ready) onChange({ ...value, ready });
  }, [look.data, ready, value, onChange]);

  if (repos.isPending) return <Skeleton rows={1} />;
  if (repos.error) return <ErrorNote error={repos.error} />;
  const pick = (repo) => { setFolder(""); onChange(repo && { repo: repo.id, name: repo.name, branch: repo.branch, folder: null, ready: false }); };
  const set = (change) => onChange({ ...value, ...change, ready: false });
  const keepFolder = () => { if (value && folder !== (value.folder ?? look.data?.folder ?? "")) set({ folder }); };
  const names = branches.data?.branches || (value ? [value.branch] : []);
  const found = look.data && foundText(look.data);
  return (
    <div className="flex min-w-0 flex-col gap-3">
      <RepoMenu repos={list} accounts={repos.data?.accounts || []} value={chosen} onChange={pick} onInstall={github.install} none={none} />
      {value && (
        <>
          <div className="grid grid-cols-2 gap-3 max-mobile:grid-cols-1">
            <label className="flex min-w-0 flex-col gap-1.5 text-ui-sm text-muted">Branch
              <Select aria-label="Branch" value={value.branch} onChange={(e) => set({ branch: e.target.value })}>{names.map((name) => <option key={name} value={name}>{name}</option>)}</Select>
            </label>
            <label className="flex min-w-0 flex-col gap-1.5 text-ui-sm text-muted">Folder
              <Input aria-label="Folder" value={folder} maxLength={200} placeholder="Top of the repository" onChange={(e) => setFolder(e.target.value)} onBlur={keepFolder} onKeyDown={(e) => e.key === "Enter" && keepFolder()} />
            </label>
          </div>
          <p aria-live="polite" className={cn("text-ui-sm", look.error ? "text-danger" : "text-muted")}>
            {look.isFetching ? "Looking at the repository…" : look.error ? look.error.message : found ? `${found}. They are deployed ${when}, and again with every push.`
              : look.data ? "Nothing to deploy there yet. Add functions/ or migrations/ and push: it is deployed then." : null}
          </p>
        </>
      )}
    </div>
  );
}

/** What an action takes: without what only the form needs. */
export const repositoryInput = (value) => (value ? { repo: value.repo, branch: value.branch, ...(value.folder == null ? {} : { folder: value.folder }) } : undefined);

export function ConnectGithub({ github }) {
  return <Button onClick={github.connect}><GithubMark />Connect GitHub</Button>;
}
