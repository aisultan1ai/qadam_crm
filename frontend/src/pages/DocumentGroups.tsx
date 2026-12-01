/**
 * Документы → «Контрагенты», «Проекты», «Договоры», «Offtake контракты».
 * /documents/by/:scope — записи, у которых есть документы или свои папки (и сколько документов);
 * /documents/by/:scope/:id — документы и папки одной записи (тот же блок, что в её карточке).
 */
import { useMemo, useState } from "react";
import { Link, Navigate, useNavigate, useParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { ExternalLink, Folder } from "lucide-react";

import { api } from "@/api/client";
import { EmptyState } from "@/components/ui";
import { SearchInput } from "@/components/page";
import { RecordPicker } from "@/components/RecordPicker";
import { RecordDocuments, type DocScope } from "@/components/RecordDocuments";
import { useDealsTitle, useOfftakeSettings } from "@/hooks/useOfftake";

type Group = { id: number; label: string; url: string; count: number };

const TITLES: Record<DocScope, { title: string; one: string; picker: string; empty: string }> = {
  company: { title: "Документы контрагентов", one: "Контрагент", picker: "company", empty: "У контрагентов пока нет документов" },
  project: { title: "Документы проектов", one: "Проект", picker: "project", empty: "У проектов пока нет документов" },
  contract: { title: "Документы договоров", one: "Договор", picker: "contract", empty: "У договоров пока нет файлов" },
  deal: { title: "Документы контрактов", one: "Контракт", picker: "deal", empty: "У контрактов пока нет документов" },
};

const isScope = (s?: string): s is DocScope => s === "company" || s === "project" || s === "contract" || s === "deal";

export default function DocumentGroups() {
  const { scope, id } = useParams();
  if (!isScope(scope)) return <Navigate to="/documents" replace />;
  if (id && /^\d+$/.test(id)) return <ScopeDocuments scope={scope} id={Number(id)} />;
  return <GroupList scope={scope} />;
}

function useScopeTitles(scope: DocScope) {
  const dealsTitle = useDealsTitle();
  const t = TITLES[scope];
  if (scope !== "deal") return t;
  return { ...t, title: `Документы: ${dealsTitle.toLowerCase()}` };
}

function GroupList({ scope }: { scope: DocScope }) {
  const nav = useNavigate();
  const t = useScopeTitles(scope);
  const [q, setQ] = useState("");
  const { data, isPending } = useQuery({
    queryKey: ["doc-groups", scope],
    queryFn: async () => (await api.get<Group[]>("/api/documents/groups", { params: { by: scope } })).data,
  });
  const rows = useMemo(() => {
    const needle = q.trim().toLowerCase();
    return (data ?? []).filter((g) => !needle || g.label.toLowerCase().includes(needle));
  }, [data, q]);

  return (
    <div className="space-y-4">
      <div className="page-header">
        <div>
          <div className="mb-0.5 text-[12px] text-zinc-500 dark:text-zinc-400">Документы</div>
          <h1 className="page-title">{t.title}</h1>
        </div>
      </div>
      <div className="flex flex-wrap items-center gap-3">
        <SearchInput value={q} onChange={setQ} placeholder="Найти в списке" />
        <div className="w-full max-w-xs">
          <RecordPicker
            target={t.picker}
            value={null}
            onChange={(v) => typeof v === "number" && nav(`/documents/by/${scope}/${v}`)}
            placeholder={`Открыть документы: ${t.one.toLowerCase()}…`}
          />
        </div>
      </div>
      {isPending ? (
        <div className="space-y-2">
          {[0, 1, 2].map((i) => (
            <div key={i} className="h-12 animate-pulse rounded-lg bg-zinc-100 dark:bg-zinc-800/60" />
          ))}
        </div>
      ) : rows.length === 0 ? (
        <EmptyState
          icon={<Folder size={28} />}
          title={q ? "Ничего не найдено" : t.empty}
          description="Документы появляются здесь, когда их загружают в карточку записи или указывают запись в свойствах документа. Найдите запись в поле выше, чтобы открыть её документы."
        />
      ) : (
        <ul className="card divide-y divide-zinc-100 dark:divide-zinc-800">
          {rows.map((g) => (
            <li key={g.id}>
              <Link to={`/documents/by/${scope}/${g.id}`} className="flex items-center gap-3 px-4 py-3 transition-colors hover:bg-zinc-50 dark:hover:bg-white/5">
                <Folder size={17} className="shrink-0 text-amber-500" />
                <span className="min-w-0 flex-1 truncate text-[13.5px] font-medium">{g.label}</span>
                <span className="text-[12.5px] tabular-nums text-zinc-500">
                  {g.count} {plural(g.count)}
                </span>
              </Link>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function plural(n: number) {
  const m10 = n % 10;
  const m100 = n % 100;
  if (m10 === 1 && m100 !== 11) return "документ";
  if (m10 >= 2 && m10 <= 4 && (m100 < 12 || m100 > 14)) return "документа";
  return "документов";
}

function ScopeDocuments({ scope, id }: { scope: DocScope; id: number }) {
  const t = useScopeTitles(scope);
  const { settings } = useOfftakeSettings();
  const { data, isError } = useQuery({
    queryKey: ["doc-scope", scope, id],
    queryFn: async () => (await api.get<{ label: string; url: string; kind: string }>("/api/documents/scope", { params: { scope_type: scope, scope_id: id } })).data,
    retry: false,
  });
  if (isError) {
    return <EmptyState title="Запись не найдена" description="Её удалили или у вас нет к ней доступа." action={<Link to={`/documents/by/${scope}`} className="btn-secondary">К списку</Link>} />;
  }
  return (
    <div className="space-y-4">
      <div className="page-header">
        <div className="min-w-0">
          <Link to={`/documents/by/${scope}`} className="mb-0.5 inline-block text-[12px] text-zinc-500 hover:text-zinc-900 dark:hover:text-white">
            {t.title} /
          </Link>
          <h1 className="page-title truncate">{data?.label ?? "…"}</h1>
        </div>
        {data && (
          <Link to={data.url} className="btn-secondary inline-flex items-center gap-1.5">
            <ExternalLink size={14} /> Открыть {t.one.toLowerCase()}
          </Link>
        )}
      </div>
      <section className="card p-4">
        <RecordDocuments scope={scope} scopeId={id} kinds={scope === "deal" ? settings?.doc_kinds : undefined} />
      </section>
    </div>
  );
}
