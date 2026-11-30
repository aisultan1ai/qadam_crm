/** Входящие → «На согласовании»: что ждёт моего решения и что я отправил(а). */
import { useState } from "react";
import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { FileSignature, FileText, Stamp } from "lucide-react";
import clsx from "clsx";

import { api } from "@/api/client";
import { EmptyState } from "@/components/ui";
import { Tabs } from "@/components/page";
import { fromNow } from "@/lib/date";
import { STATUS_TONE, type ApprovalBrief } from "@/hooks/useApprovals";

type Inbox = { to_decide: ApprovalBrief[]; sent: ApprovalBrief[] };

const fmtDue = (iso: string) => new Date(iso).toLocaleDateString("ru-RU", { day: "numeric", month: "short" });

export default function Approvals() {
  const [tab, setTab] = useState<"to_decide" | "sent">("to_decide");
  const { data, isPending } = useQuery({
    queryKey: ["approvals", "inbox"],
    queryFn: async () => (await api.get<Inbox>("/api/approvals/inbox")).data,
    refetchInterval: 60_000,
  });
  const rows = data?.[tab] ?? [];

  return (
    <div className="space-y-4">
      <div className="page-header">
        <div>
          <div className="mb-0.5 text-[12px] text-zinc-500 dark:text-zinc-400">Входящие</div>
          <h1 className="page-title">На согласовании</h1>
        </div>
      </div>
      <Tabs
        label="Согласования"
        size="sm"
        value={tab}
        onChange={setTab}
        items={[
          { key: "to_decide", label: "Ждут моего решения", count: data?.to_decide.length ?? null },
          { key: "sent", label: "Отправленные мной" },
        ]}
      />

      {isPending ? (
        <div className="space-y-2">
          {[0, 1, 2].map((i) => (
            <div key={i} className="h-16 animate-pulse rounded-xl bg-zinc-100 dark:bg-zinc-800/60" />
          ))}
        </div>
      ) : rows.length === 0 ? (
        <EmptyState
          icon={<Stamp size={28} />}
          title={tab === "to_decide" ? "Ничего не ждёт вашего решения" : "Вы ничего не отправляли на согласование"}
          description={
            tab === "to_decide"
              ? "Когда документ или договор дойдёт до вашего этапа, он появится здесь и в уведомлениях."
              : "Отправить можно из карточки документа или договора — блок «Согласование»."
          }
          help="approvals"
        />
      ) : (
        <ul className="card divide-y divide-zinc-100 dark:divide-zinc-800">
          {rows.map((r) => {
            const Icon = r.entity_type === "contract" ? FileSignature : FileText;
            return (
              <li key={r.id}>
                <Link to={r.url} className="flex items-start gap-3 px-4 py-3 transition-colors hover:bg-zinc-50 dark:hover:bg-white/5">
                  <Icon size={17} className="mt-0.5 shrink-0 text-zinc-400" />
                  <div className="min-w-0 flex-1">
                    <div className="truncate text-[13.5px] font-medium">{r.entity_label}</div>
                    <div className="mt-0.5 text-[12.5px] text-zinc-500">
                      {r.entity_type_label} · «{r.route_name}»
                      {tab === "to_decide" ? ` · от ${r.author_name}` : ""}
                      {r.step_title && (!r.status || r.status === "in_progress")
                        ? ` · этап ${r.step_no} из ${r.steps_total}: ${r.step_title}`
                        : ""}
                    </div>
                  </div>
                  <div className="shrink-0 text-right text-[12px]">
                    {tab === "sent" && r.status && (
                      <span className={clsx("chip", STATUS_TONE[r.status])}>{r.status_label}</span>
                    )}
                    {tab === "to_decide" && r.due_at && (
                      <div className={clsx(r.overdue ? "font-medium text-rose-600" : "text-zinc-500")}>
                        {r.overdue ? "просрочено" : `до ${fmtDue(r.due_at)}`}
                      </div>
                    )}
                    {tab === "to_decide" && r.activated_at && <div className="text-zinc-400">{fromNow(r.activated_at)}</div>}
                  </div>
                </Link>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
