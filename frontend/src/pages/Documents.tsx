import clsx from "clsx";
import { useEffect, useState, useRef } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { z } from "zod";
import { api, extractApiError } from "@/api/client";
import {
  FolderPlus, Folder, FileText, Upload, Trash2, Share2, Eye, Download, ChevronLeft, Pencil, History,
} from "lucide-react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { useLegalEntities } from "@/hooks/useLegalEntities";
import { DocumentMetaModal } from "@/components/DocumentMetaModal";
import { useStartableRoutes } from "@/components/ApprovalOnCreate";
import { EmptyState, Modal, FormError } from "@/components/ui";
import { useToast } from "@/components/Toast";
import { useConfirm } from "@/components/Confirm";
import { Button } from "@/components/lib/Button";
import { useAuth } from "@/store/auth";
import { FormField } from "@/components/lib/FormField";
import { DataTable, Column } from "@/components/lib/DataTable";
import { fromNow } from "@/lib/date";

type Folder = { id: number; parent_id: number | null; name: string; created_at: string };
type Doc = {
  id: number;
  folder_id: number | null;
  name: string;
  mime: string | null;
  size: number;
  version_count: number;
  is_public: boolean;
  public_slug: string | null;
  created_at: string;
  updated_at: string;
  created_by?: number | null;
  legal_entity_id?: number | null;
  legal_entity?: { id: number; short_name: string } | null;
  company_id?: number | null;
  company?: { id: number; name: string } | null;
  doc_number?: string | null;
  doc_date?: string | null;
  doc_status?: string | null;
};

const DOC_STATUS_LABEL: Record<string, string> = {
  draft: "Черновик", review: "На согласовании", approved: "Утверждён", signed: "Подписан", archived: "В архиве",
};

const folderSchema = z.object({
  name: z.string().trim().min(1, "Обязательно").max(200),
});
type FolderForm = z.infer<typeof folderSchema>;

function fmtSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

export default function DocumentsPage() {
  const me = useAuth((s) => s.me);
  const canUpload = useAuth((s) => s.can("files.upload") || !!s.me?.current_tenant?.is_owner);
  const canManageAll = useAuth((s) => s.can("files.delete") || !!s.me?.current_tenant?.is_owner);
  const canManage = (d: Doc) => canManageAll || d.created_by === me?.id;
  // Журнал просмотров — владельцу и администратору (как и сервер: settings.system).
  const canSeeViews = useAuth((s) => s.can("settings.system") || !!s.me?.current_tenant?.is_owner || !!s.me?.is_platform_admin);
  const [openViews, setOpenViews] = useState<Doc | null>(null);
  const qc = useQueryClient();
  const toast = useToast();
  const confirm = useConfirm();
  const [folderId, setFolderId] = useState<number | null>(null);
  const [breadcrumbs, setBreadcrumbs] = useState<Folder[]>([]);
  const [openNewFolder, setOpenNewFolder] = useState(false);
  const [openPreview, setOpenPreview] = useState<Doc | null>(null);
  const uploadRef = useRef<HTMLInputElement>(null);
  const le = useLegalEntities();
  const [pendingFile, setPendingFile] = useState<File | null>(null);
  // Есть маршруты согласования — при загрузке показываем окно с полем «Согласование»
  const docRoutes = useStartableRoutes("document");
  const [editDoc, setEditDoc] = useState<Doc | null>(null);
  // Карточка документа — отдельная страница /documents/:id; старые ссылки /documents?doc=12 ведут туда же
  const [sp] = useSearchParams();
  const navigate = useNavigate();
  const setCardId = (id: number) => navigate(`/documents/${id}`);
  const docParam = sp.get("doc");
  useEffect(() => {
    if (docParam && /^\d+$/.test(docParam)) navigate(`/documents/${docParam}`, { replace: true });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [docParam]);

  const { data: folders } = useQuery({
    queryKey: ["doc-folders", folderId],
    queryFn: async () =>
      (await api.get<Folder[]>("/api/documents/folders", { params: { parent_id: folderId ?? undefined } })).data,
  });
  const { data: docs, isPending } = useQuery({
    queryKey: ["docs", folderId],
    queryFn: async () =>
      (await api.get<Doc[]>("/api/documents", { params: { folder_id: folderId ?? undefined } })).data,
  });

  const upload = useMutation({
    mutationFn: async (file: File) => {
      const fd = new FormData();
      fd.append("file", file);
      if (folderId != null) fd.append("folder_id", String(folderId));
      return api.post<Doc>("/api/documents/upload", fd, { headers: { "Content-Type": "multipart/form-data" } });
    },
    onSuccess: () => {
      toast.success("Файл загружен");
      qc.invalidateQueries({ queryKey: ["docs"] });
    },
    onError: (e) => toast.error("Не удалось загрузить", extractApiError(e).message),
  });

  const publish = useMutation({
    mutationFn: (id: number) => api.post(`/api/documents/${id}/publish`),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["docs"] }),
  });
  const unpublish = useMutation({
    mutationFn: (id: number) => api.post(`/api/documents/${id}/unpublish`),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["docs"] }),
  });
  const del = useMutation({
    mutationFn: (id: number) => api.delete(`/api/documents/${id}`),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["docs"] });
      toast.success("Документ удалён");
    },
    onError: (e) => toast.error("Не удалось удалить", extractApiError(e).message),
  });

  const openFolder = (f: Folder) => {
    setBreadcrumbs([...breadcrumbs, f]);
    setFolderId(f.id);
  };
  const goUp = () => {
    if (breadcrumbs.length === 0) return;
    const nb = breadcrumbs.slice(0, -1);
    setBreadcrumbs(nb);
    setFolderId(nb.length > 0 ? nb[nb.length - 1].id : null);
  };
  const goRoot = () => {
    setBreadcrumbs([]);
    setFolderId(null);
  };

  const columns: Column<Doc>[] = [
    {
      key: "name",
      header: "Имя",
      sortable: true,
      sortAccessor: (d) => d.name,
      render: (d) => (
        <div className="flex items-center gap-2">
          <FileText size={14} className="shrink-0 text-neutral-400" />
          <button type="button" className="truncate text-left font-medium hover:text-brand-700 hover:underline dark:hover:text-brand-300" onClick={() => setCardId(d.id)}>
            {d.name}
          </button>
          {d.doc_number && <span className="shrink-0 text-xs text-neutral-500">№ {d.doc_number}</span>}
          {d.doc_status && (
            <span className="shrink-0 rounded bg-neutral-100 px-1.5 py-0.5 text-[10.5px] font-medium text-neutral-600 dark:bg-white/10 dark:text-neutral-300">
              {DOC_STATUS_LABEL[d.doc_status] ?? d.doc_status}
            </span>
          )}
          {d.is_public && (
            <span className="rounded bg-emerald-200 px-1.5 py-0.5 text-[10px] font-medium text-emerald-900 dark:bg-emerald-950/50 dark:text-emerald-200">
              public
            </span>
          )}
        </div>
      ),
    },
    ...(le.multi
      ? [
          {
            key: "legal",
            header: "Юрлицо",
            width: 160,
            render: (d: Doc) => <span className="truncate text-xs text-neutral-500">{d.legal_entity?.short_name ?? "—"}</span>,
          } as Column<Doc>,
        ]
      : []),
    ...((docs ?? []).some((d) => d.company)
      ? [
          {
            key: "company",
            header: "Контрагент",
            width: 180,
            render: (d: Doc) =>
              d.company ? (
                <Link to={`/contacts/companies/${d.company.id}`} className="truncate text-xs text-brand-700 hover:underline dark:text-brand-300">
                  {d.company.name}
                </Link>
              ) : (
                <span className="text-xs text-neutral-400">—</span>
              ),
          } as Column<Doc>,
        ]
      : []),
    {
      key: "size",
      header: "Размер",
      width: 100,
      sortable: true,
      sortAccessor: (d) => d.size,
      render: (d) => <span className="text-xs text-neutral-500 tabular-nums">{fmtSize(d.size)}</span>,
    },
    {
      key: "versions",
      header: "Версий",
      width: 80,
      render: (d) => (
        <button type="button" className="text-xs tabular-nums text-neutral-500 hover:text-brand-700 hover:underline" onClick={() => setCardId(d.id)} title="Версии документа">
          v{d.version_count}
        </button>
      ),
    },
    {
      key: "updated",
      header: "Обновлён",
      width: 130,
      sortable: true,
      sortAccessor: (d) => new Date(d.updated_at),
      render: (d) => <span className="text-xs text-neutral-500">{fromNow(d.updated_at)}</span>,
    },
    {
      key: "actions",
      header: "",
      align: "right",
      width: 190,
      render: (d) => (
        <div className="flex items-center justify-end gap-1">
          <Button variant="ghost" size="icon" onClick={() => setOpenPreview(d)} title="Просмотр" aria-label="Просмотр">
            <Eye size={13} />
          </Button>
          {canSeeViews && (
            <Button variant="ghost" size="icon" onClick={() => setOpenViews(d)} title="Кто открывал" aria-label="Кто открывал">
              <History size={13} />
            </Button>
          )}
          {d.is_public && d.public_slug && (
            <a
              href={`/api/public/documents/${d.public_slug}/download`}
              target="_blank"
              rel="noreferrer"
              className="btn-ghost !p-1.5"
              title="Скачать"
            >
              <Download size={13} />
            </a>
          )}
          {canManage(d) && (
            <Button variant="ghost" size="icon" onClick={() => setEditDoc(d)} title="Свойства" aria-label="Свойства документа">
              <Pencil size={13} />
            </Button>
          )}
          {!canManage(d) ? null : d.is_public ? (
            <Button
              variant="ghost"
              size="icon"
              className="text-emerald-600"
              onClick={() => unpublish.mutate(d.id)}
              title="Убрать публичность"
              aria-label="Убрать публичность"
            >
              <Share2 size={13} />
            </Button>
          ) : (
            <Button
              variant="ghost"
              size="icon"
              onClick={() => publish.mutate(d.id)}
              title="Опубликовать"
              aria-label="Опубликовать"
            >
              <Share2 size={13} />
            </Button>
          )}
          {canManage(d) && <Button
            variant="ghost"
            size="icon"
            className="text-rose-500"
            onClick={() =>
              confirm({
                title: "Удалить документ?",
                message: `«${d.name}» будет удалён.`,
                danger: true,
                confirmLabel: "Удалить",
                onConfirm: () => del.mutateAsync(d.id),
              })
            }
            aria-label="Удалить"
          >
            <Trash2 size={13} />
          </Button>}
        </div>
      ),
    },
  ];

  return (
    <div className="space-y-5">
      <div className="page-header">
        <div>
          <div className="mb-0.5 text-[12px] text-zinc-500 dark:text-zinc-400">Документы</div>
          <h1 className="page-title">Документы компании</h1>
        </div>
        <div className={clsx("flex items-center gap-2", !canUpload && "hidden")}>
          <Button variant="secondary" leftIcon={<FolderPlus size={15} />} onClick={() => setOpenNewFolder(true)}>
            Папка
          </Button>
          <input
            ref={uploadRef}
            type="file"
            className="hidden"
            onChange={(e) => {
              const f = e.target.files?.[0];
              if (f) {
                if (le.multi || docRoutes.length > 0) setPendingFile(f);
                else upload.mutate(f);
              }
              e.target.value = "";
            }}
          />
          <Button
            variant="primary"
            leftIcon={<Upload size={15} />}
            isLoading={upload.isPending}
            onClick={() => uploadRef.current?.click()}
          >
            Загрузить файл
          </Button>
        </div>
      </div>

      <div className="flex items-center gap-2 text-sm">
        {breadcrumbs.length > 0 && (
          <Button variant="ghost" size="icon" onClick={goUp} aria-label="Наверх">
            <ChevronLeft size={14} />
          </Button>
        )}
        <button onClick={goRoot} className="hover:text-brand-600">
          Корень
        </button>
        {breadcrumbs.map((b, i) => (
          <span key={b.id}>
            <span className="text-neutral-400"> / </span>
            <button
              onClick={() => {
                setBreadcrumbs(breadcrumbs.slice(0, i + 1));
                setFolderId(b.id);
              }}
              className="hover:text-brand-600"
            >
              {b.name}
            </button>
          </span>
        ))}
      </div>

      {(folders && folders.length > 0) && (
        <div className="grid gap-2 md:grid-cols-3 lg:grid-cols-4">
          {folders.map((f) => (
            <button
              key={f.id}
              onClick={() => openFolder(f)}
              className="flex items-center gap-2 rounded-lg border border-neutral-200 bg-white p-3 text-left hover:border-brand-500 hover:shadow-sm dark:border-neutral-800 dark:bg-neutral-900/50"
            >
              <Folder size={18} className="text-amber-500" />
              <span className="truncate font-medium">{f.name}</span>
            </button>
          ))}
        </div>
      )}

      {!isPending && (!docs || docs.length === 0) ? (
        <EmptyState
          icon={<FileText size={32} />}
          title="В этой папке пусто"
          description="Файлы компании с версиями: загрузите файл или создайте вложенную папку."
          help="documents"
        />
      ) : (
        <DataTable
          columns={columns}
          rows={docs ?? []}
          rowKey={(d) => d.id}
          isLoading={isPending}
          initialSort={{ key: "updated", direction: "desc" }}
        />
      )}

      {openNewFolder && (
        <NewFolderModal parentId={folderId} onClose={() => setOpenNewFolder(false)} />
      )}
      {openPreview && <PreviewModal doc={openPreview} onClose={() => setOpenPreview(null)} />}
      {pendingFile && (
        <DocumentMetaModal
          file={pendingFile}
          folderId={folderId}
          onClose={() => setPendingFile(null)}
          onDone={() => toast.success("Файл загружен")}
        />
      )}
      {editDoc && <DocumentMetaModal doc={editDoc} onClose={() => setEditDoc(null)} />}
      {openViews && <ViewsModal doc={openViews} onClose={() => setOpenViews(null)} />}
    </div>
  );
}

function NewFolderModal({ parentId, onClose }: { parentId: number | null; onClose: () => void }) {
  const qc = useQueryClient();
  const [serverError, setServerError] = useState<string | null>(null);
  const {
    register,
    handleSubmit,
    formState: { errors, isSubmitting },
  } = useForm<FolderForm>({
    resolver: zodResolver(folderSchema),
    defaultValues: { name: "" },
  });

  const onSubmit = handleSubmit(async (data) => {
    setServerError(null);
    try {
      await api.post("/api/documents/folders", { name: data.name, parent_id: parentId });
      qc.invalidateQueries({ queryKey: ["doc-folders"] });
      onClose();
    } catch (e) {
      setServerError(extractApiError(e).message);
    }
  });

  return (
    <Modal open onClose={onClose} title="Новая папка" size="sm">
      <form onSubmit={onSubmit} className="space-y-3" noValidate>
        <FormField label="Название" required error={errors.name?.message}>
          <input className="input" autoFocus {...register("name")} />
        </FormField>
        <FormError msg={serverError} />
        <div className="flex justify-end gap-2 pt-2">
          <Button variant="ghost" onClick={onClose}>Отмена</Button>
          <Button type="submit" variant="primary" isLoading={isSubmitting}>Создать</Button>
        </div>
      </form>
    </Modal>
  );
}

function PreviewModal({ doc, onClose }: { doc: Doc; onClose: () => void }) {
  const { data } = useQuery({
    queryKey: ["doc-preview", doc.id],
    queryFn: async () => (await api.get<{ kind: string; url: string | null; message: string | null }>(`/api/documents/${doc.id}/preview-url`)).data,
  });

  return (
    <Modal open onClose={onClose} title={doc.name} size="xl">
      {!data ? (
        <div className="h-96 animate-pulse rounded bg-neutral-100 dark:bg-neutral-800/60" />
      ) : data.kind === "download_only" ? (
        <div className="py-8 text-center">
          <FileText size={48} className="mx-auto mb-3 text-neutral-400" />
          <div className="text-sm text-neutral-500">{data.message || "Онлайн-просмотр недоступен"}</div>
          <div className="mt-3 text-xs text-neutral-400">Опубликуйте документ, чтобы получить публичную ссылку для просмотра</div>
        </div>
      ) : data.url ? (
        <iframe src={data.url} className="h-[70vh] w-full rounded border border-neutral-200 dark:border-neutral-800" title={doc.name} />
      ) : (
        <div className="py-8 text-center text-sm text-neutral-500">Не удалось получить preview</div>
      )}
    </Modal>
  );
}

type RecordView = {
  id: number;
  user: { id: number; name: string; email?: string | null } | null;
  ip: string | null;
  user_agent: string | null;
  viewed_at: string;
};

/** Кто открывал документ: просмотр и скачивание (повторы одного человека в течение 10 минут — одной строкой). */
function ViewsModal({ doc, onClose }: { doc: Doc; onClose: () => void }) {
  const { data, isPending, error } = useQuery({
    queryKey: ["record-views", "document", doc.id],
    queryFn: async () =>
      (await api.get<RecordView[]>("/api/record-views", { params: { entity_type: "document", entity_id: doc.id } })).data,
  });

  return (
    <Modal open onClose={onClose} title={`Кто открывал: ${doc.name}`} size="lg">
      <p className="mb-3 text-xs text-neutral-500">
        Просмотры и скачивания документа. Если человек открывал его несколько раз подряд, в течение 10 минут это одна запись.
      </p>
      {isPending ? (
        <div className="h-40 animate-pulse rounded bg-neutral-100 dark:bg-neutral-800/60" />
      ) : error ? (
        <FormError msg={extractApiError(error).message} />
      ) : !data || data.length === 0 ? (
        <div className="py-8 text-center text-sm text-neutral-500">Документ ещё никто не открывал</div>
      ) : (
        <div className="max-h-[60vh] overflow-y-auto rounded-lg border border-neutral-200 dark:border-neutral-800">
          <table className="w-full text-sm">
            <thead className="sticky top-0 bg-neutral-50 text-left text-xs text-neutral-500 dark:bg-neutral-900">
              <tr>
                <th className="px-3 py-2 font-medium">Кто</th>
                <th className="px-3 py-2 font-medium">Когда</th>
                <th className="px-3 py-2 font-medium">IP-адрес</th>
              </tr>
            </thead>
            <tbody>
              {data.map((v) => (
                <tr key={v.id} className="border-t border-neutral-100 dark:border-neutral-800">
                  <td className="px-3 py-2">
                    {v.user ? (
                      <span className="font-medium">{v.user.name}</span>
                    ) : (
                      <span className="text-neutral-500">По открытой ссылке, без входа</span>
                    )}
                  </td>
                  <td className="px-3 py-2 text-neutral-600 dark:text-neutral-400" title={fromNow(v.viewed_at)}>
                    {new Date(v.viewed_at).toLocaleString("ru-RU")}
                  </td>
                  <td className="px-3 py-2 font-mono text-xs text-neutral-600 dark:text-neutral-400" title={v.user_agent ?? undefined}>
                    {v.ip || "—"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Modal>
  );
}
