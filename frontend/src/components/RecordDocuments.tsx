/**
 * Документы записи — контрагента, проекта, договора или offtake-контракта — со своими папками.
 * Папки создаются прямо здесь и принадлежат этой записи; файл, загруженный в папку, привязывается к записи.
 * Один и тот же компонент — в карточке записи и в разделе «Документы → По контрагентам/проектам/…».
 *
 * Внутри форм (страница контракта) — без <form>: кнопки type="button", Enter в поле обрабатывается вручную.
 */
import { useRef, useState } from "react";
import { Link } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronRight, Download, FileText, Folder, FolderPlus, Pencil, Trash2, Upload, X, Check } from "lucide-react";

import { api, extractApiError } from "@/api/client";
import { Button } from "@/components/lib/Button";
import { useToast } from "@/components/Toast";
import { useConfirm } from "@/components/Confirm";
import { useAuth } from "@/store/auth";
import { fromNow } from "@/lib/date";

export type DocScope = "company" | "project" | "contract" | "deal";

const FIELD: Record<DocScope, string> = { company: "company_id", project: "project_id", contract: "contract_id", deal: "deal_id" };

type FolderRow = { id: number; name: string; parent_id: number | null; created_by: number | null };
type DocRow = { id: number; name: string; size: number; updated_at: string; created_by: number | null; doc_kind?: string | null };

function fmtSize(n: number) {
  if (n < 1024) return `${n} Б`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(0)} КБ`;
  return `${(n / 1024 / 1024).toFixed(1)} МБ`;
}

export function RecordDocuments({
  scope,
  scopeId,
  kinds,
  onChanged,
  emptyText = "Файлов и папок пока нет.",
}: {
  scope: DocScope;
  scopeId: number;
  /** Виды документов (offtake: NDA, Term Sheet…) — необязательная пометка при загрузке, нужна для правил стадий. */
  kinds?: Record<string, string>;
  onChanged?: () => void;
  emptyText?: string;
}) {
  const qc = useQueryClient();
  const toast = useToast();
  const confirm = useConfirm();
  const { can, me } = useAuth();
  const isOwner = !!me?.current_tenant?.is_owner;
  const canUpload = can("files.upload") || isOwner;
  const canManageAll = can("files.delete") || isOwner;
  const fileRef = useRef<HTMLInputElement>(null);
  const [folderId, setFolderId] = useState<number | null>(null);
  const [kind, setKind] = useState("");
  const [busy, setBusy] = useState(false);
  const [newFolder, setNewFolder] = useState<string | null>(null);
  const [renaming, setRenaming] = useState<{ id: number; name: string } | null>(null);

  const key = ["record-docs", scope, scopeId, folderId] as const;
  const folders = useQuery({
    queryKey: [...key, "folders"],
    queryFn: async () =>
      (
        await api.get<FolderRow[]>("/api/documents/folders", {
          params: folderId ? { parent_id: folderId } : { scope_type: scope, scope_id: scopeId },
        })
      ).data,
  });
  const docs = useQuery({
    queryKey: [...key, "docs"],
    queryFn: async () =>
      (
        await api.get<DocRow[]>("/api/documents", {
          params: folderId ? { folder_id: folderId } : { [FIELD[scope]]: scopeId, root_only: true },
        })
      ).data,
  });
  const path = useQuery({
    queryKey: ["doc-folder-path", folderId],
    queryFn: async () => (await api.get<FolderRow[]>(`/api/documents/folders/${folderId}/path`)).data,
    enabled: folderId != null,
  });

  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["record-docs", scope, scopeId] });
    qc.invalidateQueries({ queryKey: ["docs"] });
    qc.invalidateQueries({ queryKey: ["doc-groups"] });
    qc.invalidateQueries({ queryKey: ["company-docs"] });
    onChanged?.();
  };

  const upload = async (files: FileList) => {
    setBusy(true);
    try {
      for (const file of Array.from(files)) {
        const fd = new FormData();
        fd.append("file", file);
        fd.append(FIELD[scope], String(scopeId));
        if (folderId) fd.append("folder_id", String(folderId));
        if (kind) fd.append("doc_kind", kind);
        await api.post("/api/documents/upload", fd, { headers: { "Content-Type": "multipart/form-data" } });
      }
      refresh();
      toast.success(files.length > 1 ? `Загружено файлов: ${files.length}` : "Файл загружен");
    } catch (e) {
      toast.error("Не удалось загрузить файл", extractApiError(e).message);
    } finally {
      setBusy(false);
    }
  };

  const createFolder = useMutation({
    mutationFn: (name: string) =>
      api.post("/api/documents/folders", folderId ? { name, parent_id: folderId } : { name, scope_type: scope, scope_id: scopeId }),
    onSuccess: () => {
      setNewFolder(null);
      refresh();
    },
    onError: (e) => toast.error("Не удалось создать папку", extractApiError(e).message),
  });
  const renameFolder = useMutation({
    mutationFn: (v: { id: number; name: string }) => api.patch(`/api/documents/folders/${v.id}`, { name: v.name }),
    onSuccess: () => {
      setRenaming(null);
      refresh();
      qc.invalidateQueries({ queryKey: ["doc-folder-path"] });
    },
    onError: (e) => toast.error("Не удалось переименовать", extractApiError(e).message),
  });

  const download = async (d: DocRow) => {
    try {
      const res = await api.get(`/api/documents/${d.id}/download-internal`, { responseType: "blob" });
      const url = URL.createObjectURL(res.data as Blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = d.name;
      a.click();
      setTimeout(() => URL.revokeObjectURL(url), 10_000);
    } catch (e) {
      toast.error("Не удалось скачать файл", extractApiError(e).message);
    }
  };

  const enter = (e: React.KeyboardEvent, ok: () => void, cancel: () => void) => {
    if (e.key === "Enter") {
      e.preventDefault();
      ok();
    } else if (e.key === "Escape") {
      e.preventDefault();
      e.stopPropagation();
      cancel();
    }
  };

  const fl = folders.data ?? [];
  const dl = docs.data ?? [];
  const loading = folders.isPending || docs.isPending;

  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <nav aria-label="Папки" className="flex min-w-0 flex-wrap items-center gap-1 text-[13px]">
          <button
            type="button"
            className={folderId ? "text-brand-700 hover:underline dark:text-brand-300" : "font-semibold"}
            onClick={() => setFolderId(null)}
          >
            Все файлы
          </button>
          {(path.data ?? []).map((f, i, arr) => (
            <span key={f.id} className="flex items-center gap-1">
              <ChevronRight size={13} className="text-zinc-400" />
              {i === arr.length - 1 ? (
                <span className="font-semibold">{f.name}</span>
              ) : (
                <button type="button" className="text-brand-700 hover:underline dark:text-brand-300" onClick={() => setFolderId(f.id)}>
                  {f.name}
                </button>
              )}
            </span>
          ))}
        </nav>
        {canUpload && (
          <div className="flex flex-wrap items-center gap-2">
            {kinds && (
              <select className="input !h-8 !w-auto !py-0 text-[12.5px]" value={kind} onChange={(e) => setKind(e.target.value)} aria-label="Вид документа для загрузки">
                <option value="">Вид: не указан</option>
                {Object.entries(kinds).map(([k, l]) => (
                  <option key={k} value={k}>
                    {l}
                  </option>
                ))}
              </select>
            )}
            <Button type="button" size="sm" variant="ghost" leftIcon={<FolderPlus size={14} />} onClick={() => setNewFolder("")}>
              Папка
            </Button>
            <input
              ref={fileRef}
              type="file"
              multiple
              className="hidden"
              onChange={(e) => {
                if (e.target.files?.length) void upload(e.target.files);
                e.target.value = "";
              }}
            />
            <Button type="button" size="sm" variant="secondary" isLoading={busy} leftIcon={<Upload size={13} />} onClick={() => fileRef.current?.click()}>
              Загрузить
            </Button>
          </div>
        )}
      </div>

      <ul className="divide-y divide-zinc-100 rounded-lg border border-zinc-200 dark:divide-zinc-800 dark:border-zinc-700">
        {newFolder !== null && (
          <li className="flex items-center gap-2 px-3 py-2">
            <Folder size={16} className="shrink-0 text-amber-500" />
            <input
              className="input !h-8 flex-1"
              autoFocus
              placeholder="Название папки"
              aria-label="Название новой папки"
              maxLength={200}
              value={newFolder}
              onChange={(e) => setNewFolder(e.target.value)}
              onKeyDown={(e) => enter(e, () => newFolder.trim() && createFolder.mutate(newFolder.trim()), () => setNewFolder(null))}
            />
            <Button type="button" size="icon" variant="ghost" aria-label="Создать папку" onClick={() => newFolder.trim() && createFolder.mutate(newFolder.trim())}>
              <Check size={14} />
            </Button>
            <Button type="button" size="icon" variant="ghost" aria-label="Отмена" onClick={() => setNewFolder(null)}>
              <X size={14} />
            </Button>
          </li>
        )}
        {loading ? (
          <li className="px-3 py-3">
            <div className="h-6 animate-pulse rounded bg-zinc-100 dark:bg-zinc-800/60" />
          </li>
        ) : fl.length === 0 && dl.length === 0 && newFolder === null ? (
          <li className="px-3 py-4 text-[13px] text-zinc-500">{folderId ? "Папка пуста." : emptyText}</li>
        ) : null}
        {fl.map((f) => (
          <li key={`f${f.id}`} className="group flex items-center gap-2 px-3 py-2 text-[13.5px]">
            <Folder size={16} className="shrink-0 text-amber-500" />
            {renaming?.id === f.id ? (
              <input
                className="input !h-8 flex-1"
                autoFocus
                aria-label="Новое название папки"
                maxLength={200}
                value={renaming.name}
                onChange={(e) => setRenaming({ id: f.id, name: e.target.value })}
                onKeyDown={(e) => enter(e, () => renaming.name.trim() && renameFolder.mutate({ id: f.id, name: renaming.name.trim() }), () => setRenaming(null))}
                onBlur={() => setRenaming(null)}
              />
            ) : (
              <button type="button" className="min-w-0 flex-1 truncate text-left font-medium hover:text-brand-700 dark:hover:text-brand-300" onClick={() => setFolderId(f.id)}>
                {f.name}
              </button>
            )}
            {canUpload && renaming?.id !== f.id && (
              <span className="flex opacity-0 transition-opacity group-hover:opacity-100 focus-within:opacity-100">
                <Button type="button" size="icon" variant="ghost" aria-label={`Переименовать папку «${f.name}»`} onClick={() => setRenaming({ id: f.id, name: f.name })}>
                  <Pencil size={13} />
                </Button>
                {(canManageAll || f.created_by === me?.id) && (
                  <Button
                    type="button"
                    size="icon"
                    variant="ghost"
                    className="text-rose-500"
                    aria-label={`Удалить папку «${f.name}»`}
                    onClick={() =>
                      confirm({
                        title: "Удалить папку?",
                        message: `Папка «${f.name}» удалится, если она пуста.`,
                        danger: true,
                        confirmLabel: "Удалить",
                        onConfirm: async () => {
                          try {
                            await api.delete(`/api/documents/folders/${f.id}`);
                            refresh();
                          } catch (e) {
                            toast.error("Не удалось удалить папку", extractApiError(e).message);
                          }
                        },
                      })
                    }
                  >
                    <Trash2 size={13} />
                  </Button>
                )}
              </span>
            )}
          </li>
        ))}
        {dl.map((d) => (
          <li key={`d${d.id}`} className="group flex items-center gap-2 px-3 py-2 text-[13.5px]">
            <FileText size={16} className="shrink-0 text-zinc-400" />
            <div className="min-w-0 flex-1">
              <Link to={`/documents/${d.id}`} className="block truncate font-medium hover:text-brand-700 dark:hover:text-brand-300">
                {d.name}
              </Link>
              <div className="text-[12px] text-zinc-500">
                {[d.doc_kind && kinds?.[d.doc_kind], fmtSize(d.size), fromNow(d.updated_at)].filter(Boolean).join(" · ")}
              </div>
            </div>
            <Button type="button" size="icon" variant="ghost" aria-label={`Скачать «${d.name}»`} onClick={() => download(d)}>
              <Download size={13} />
            </Button>
            {(canManageAll || d.created_by === me?.id) && (
              <Button
                type="button"
                size="icon"
                variant="ghost"
                className="text-rose-500 opacity-0 transition-opacity group-hover:opacity-100 focus:opacity-100"
                aria-label={`Удалить «${d.name}»`}
                onClick={() =>
                  confirm({
                    title: "Удалить документ?",
                    message: `«${d.name}» будет удалён вместе с версиями.`,
                    danger: true,
                    confirmLabel: "Удалить",
                    onConfirm: async () => {
                      try {
                        await api.delete(`/api/documents/${d.id}`);
                        refresh();
                      } catch (e) {
                        toast.error("Не удалось удалить", extractApiError(e).message);
                      }
                    },
                  })
                }
              >
                <Trash2 size={13} />
              </Button>
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}
