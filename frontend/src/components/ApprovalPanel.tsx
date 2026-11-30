/**
 * Блок «Согласование» в карточке документа и договора.
 *
 * Нет идущего согласования — кнопка «Отправить на согласование» (выбор маршрута и комментарий).
 * Идёт — цепочка этапов: кто согласует, кто уже согласовал, срок; у согласующего активного этапа —
 * «Согласовать», «Вернуть на предыдущий этап», «Отклонить»; у автора — «Отозвать».
 * Ниже — ход согласования (журнал решений) и прошлые запуски.
 */
import { useState } from "react";
import { Link } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, Check, CheckCircle2, ChevronDown, Circle, CircleDot, Send, Undo2, X } from "lucide-react";
import clsx from "clsx";

import { api, extractApiError } from "@/api/client";
import { FormError, Modal } from "@/components/ui";
import { Button } from "@/components/lib/Button";
import { FormField } from "@/components/lib/FormField";
import { Panel } from "@/components/page";
import { useToast } from "@/components/Toast";
import { useConfirm } from "@/components/Confirm";
import { formatDateTime } from "@/lib/date";
import {
  STATUS_TONE, invalidateApprovals,
  type ApprovalEntity, type ApprovalRequest, type ApprovalRoute, type EntityApprovals,
} from "@/hooks/useApprovals";

const fmtDue = (iso: string) => new Date(iso).toLocaleDateString("ru-RU", { day: "numeric", month: "short" });

export function ApprovalPanel({
  entityType,
  entityId,
  plain = false,
}: {
  entityType: ApprovalEntity;
  entityId: number;
  /** Без рамки панели — внутри окна карточки документа. */
  plain?: boolean;
}) {
  const { data, isPending, error } = useQuery({
    queryKey: ["approvals", entityType, entityId],
    queryFn: async () => (await api.get<EntityApprovals>(`/api/approvals/for/${entityType}/${entityId}`)).data,
  });
  const [starting, setStarting] = useState(false);
  const [showOld, setShowOld] = useState(false);

  const current = data?.requests[0];
  const older = data?.requests.slice(1) ?? [];

  const body = isPending ? (
    <div className="h-16 animate-pulse rounded-lg bg-zinc-100 dark:bg-zinc-800/60" />
  ) : error || !data ? (
    <FormError msg={extractApiError(error).message} />
  ) : (
    <div className="space-y-4">
      {current ? (
        <RequestView req={current} />
      ) : (
        <p className="text-[13px] text-zinc-500">
          {entityType === "document" ? "Документ" : "Договор"} ещё не отправляли на согласование.
        </p>
      )}

      {data.can_start && (
        <div className="flex flex-wrap items-center gap-2">
          <Button size="sm" variant={current ? "secondary" : "primary"} leftIcon={<Send size={13} />} onClick={() => setStarting(true)}>
            {current ? "Отправить на согласование снова" : "Отправить на согласование"}
          </Button>
        </div>
      )}

      {older.length > 0 && (
        <div className="border-t border-zinc-100 pt-3 dark:border-zinc-800">
          <button
            type="button"
            className="inline-flex items-center gap-1 text-[12.5px] text-zinc-500 hover:text-zinc-900 dark:hover:text-white"
            onClick={() => setShowOld((v) => !v)}
            aria-expanded={showOld}
          >
            <ChevronDown size={14} className={clsx("transition-transform", showOld && "rotate-180")} />
            Прошлые согласования: {older.length}
          </button>
          {showOld && (
            <ul className="mt-2 space-y-3">
              {older.map((r) => (
                <li key={r.id} className="rounded-lg border border-zinc-100 p-3 dark:border-zinc-800">
                  <div className="mb-1.5 flex flex-wrap items-center gap-2 text-[12.5px]">
                    <span className={clsx("chip", STATUS_TONE[r.status])}>{r.status_label}</span>
                    <span className="text-zinc-500">
                      «{r.route_name}» · {r.created_at ? formatDateTime(r.created_at) : ""}
                    </span>
                  </div>
                  <DecisionLog req={r} />
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  );

  const content = (
    <>
      {body}
      {starting && data && (
        <StartModal entityType={entityType} entityId={entityId} routes={data.routes} canManage={data.can_manage_routes} onClose={() => setStarting(false)} />
      )}
    </>
  );

  if (plain) {
    return (
      <section aria-label="Согласование" className="space-y-3">
        <h3 className="text-sm font-semibold">Согласование</h3>
        {content}
      </section>
    );
  }
  return <Panel title="Согласование">{content}</Panel>;
}

// ---------------------------------------------------------------------------
// Текущее согласование
// ---------------------------------------------------------------------------

function RequestView({ req }: { req: ApprovalRequest }) {
  const qc = useQueryClient();
  const toast = useToast();
  const confirm = useConfirm();
  const [deciding, setDeciding] = useState<"approve" | "return" | "reject" | null>(null);
  const active = req.steps.find((s) => s.status === "active");
  const prev = active ? req.steps.find((s) => s.position === active.position - 1) : undefined;

  const cancel = useMutation({
    mutationFn: async () => (await api.post(`/api/approvals/${req.id}/cancel`, {})).data,
    onSuccess: () => {
      invalidateApprovals(qc, req.entity_type, req.entity_id);
      toast.success("Отозвано с согласования");
    },
    onError: (e) => toast.error("Не удалось отозвать", extractApiError(e).message),
  });

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2 text-[12.5px]">
        <span className={clsx("chip", STATUS_TONE[req.status])}>{req.status_label}</span>
        <span className="text-zinc-500">
          Маршрут «{req.route_name}»{req.author ? ` · отправил(а) ${req.author.name}` : ""}
          {req.created_at ? ` · ${formatDateTime(req.created_at)}` : ""}
        </span>
      </div>

      {req.comment && (
        <p className="rounded-lg bg-zinc-50 px-3 py-2 text-[13px] text-zinc-700 dark:bg-white/5 dark:text-zinc-300">{req.comment}</p>
      )}

      {req.version_changed && req.status === "in_progress" && (
        <div role="alert" className="flex items-start gap-2 rounded-lg border border-amber-200 bg-amber-50 p-2.5 text-[12.5px] text-amber-900 dark:border-amber-800/60 dark:bg-amber-950/30 dark:text-amber-200">
          <AlertTriangle size={15} className="mt-px shrink-0" />
          Файл заменили новой версией после отправки на согласование. Проверьте, что согласуете актуальный текст.
        </div>
      )}
      {req.version_changed && req.status === "approved" && (
        <div role="alert" className="flex items-start gap-2 rounded-lg border border-amber-200 bg-amber-50 p-2.5 text-[12.5px] text-amber-900 dark:border-amber-800/60 dark:bg-amber-950/30 dark:text-amber-200">
          <AlertTriangle size={15} className="mt-px shrink-0" />
          Файл изменили после согласования — текущая версия не та, что согласовали.
        </div>
      )}

      <ol className="space-y-0">
        {req.steps.map((s, i) => {
          const last = i === req.steps.length - 1;
          const Icon = s.status === "approved" ? CheckCircle2 : s.status === "active" && req.status === "in_progress" ? CircleDot : Circle;
          return (
            <li key={s.id} className="relative flex gap-3 pb-3 last:pb-0">
              {!last && <span aria-hidden className="absolute left-[9px] top-6 h-[calc(100%-20px)] w-px bg-zinc-200 dark:bg-zinc-700" />}
              <Icon
                size={19}
                className={clsx(
                  "mt-0.5 shrink-0",
                  s.status === "approved" ? "text-emerald-600" : s.status === "active" && req.status === "in_progress" ? "text-brand-600" : "text-zinc-300 dark:text-zinc-600",
                )}
              />
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-baseline gap-x-2">
                  <span className={clsx("text-[13.5px]", s.status === "active" && req.status === "in_progress" ? "font-semibold" : "font-medium")}>
                    {s.position + 1}. {s.title}
                  </span>
                  <span className="text-[12px] text-zinc-500">
                    {s.assignee_label}
                    {s.approvers.length > 1 ? ` · ${s.rule_label.toLowerCase()}` : ""}
                  </span>
                  {s.status === "active" && req.status === "in_progress" && s.due_at && (
                    <span className={clsx("text-[12px]", s.overdue ? "font-medium text-rose-600" : "text-zinc-500")}>
                      {s.overdue ? "просрочено, срок был " : "до "}
                      {fmtDue(s.due_at)}
                    </span>
                  )}
                </div>
                {s.approvers.length > 0 && (
                  <div className="mt-1 flex flex-wrap gap-1.5">
                    {s.approvers.map((a) => (
                      <span
                        key={a.id}
                        className={clsx(
                          "inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[12px]",
                          a.approved || s.status === "approved"
                            ? "bg-emerald-50 text-emerald-700 dark:bg-emerald-500/15 dark:text-emerald-300"
                            : "bg-zinc-100 text-zinc-600 dark:bg-white/5 dark:text-zinc-300",
                        )}
                      >
                        {a.approved && <Check size={12} />}
                        {a.name}
                      </span>
                    ))}
                  </div>
                )}
              </div>
            </li>
          );
        })}
      </ol>

      {(req.can_approve || req.can_cancel) && (
        <div className="flex flex-wrap items-center gap-2">
          {req.can_approve && (
            <Button size="sm" variant="primary" leftIcon={<Check size={14} />} onClick={() => setDeciding("approve")}>
              Согласовать
            </Button>
          )}
          {req.can_return && prev && (
            <Button size="sm" variant="secondary" leftIcon={<Undo2 size={14} />} onClick={() => setDeciding("return")}>
              Вернуть на «{prev.title}»
            </Button>
          )}
          {req.can_reject && (
            <Button size="sm" variant="ghost" className="text-rose-600" leftIcon={<X size={14} />} onClick={() => setDeciding("reject")}>
              Отклонить
            </Button>
          )}
          {req.can_cancel && (
            <Button
              size="sm"
              variant="ghost"
              className="ml-auto"
              isLoading={cancel.isPending}
              onClick={() =>
                confirm({
                  title: "Отозвать с согласования?",
                  message: "Согласование остановится, согласующие получат уведомление. Отправить заново можно в любой момент.",
                  confirmLabel: "Отозвать",
                  onConfirm: () => cancel.mutateAsync(),
                })
              }
            >
              Отозвать
            </Button>
          )}
        </div>
      )}

      {req.decisions.length > 0 && (
        <div className="border-t border-zinc-100 pt-3 dark:border-zinc-800">
          <div className="mb-1.5 text-[12px] font-medium text-zinc-500">Ход согласования</div>
          <DecisionLog req={req} />
        </div>
      )}

      {deciding && <DecideModal req={req} kind={deciding} prevTitle={prev?.title} onClose={() => setDeciding(null)} />}
    </div>
  );
}

function DecisionLog({ req }: { req: ApprovalRequest }) {
  if (req.decisions.length === 0) return <p className="text-[12.5px] text-zinc-400">Решений не было</p>;
  return (
    <ul className="space-y-1.5">
      {req.decisions.map((d) => (
        <li key={d.id} className="text-[12.5px] leading-snug">
          <span className="font-medium text-zinc-800 dark:text-zinc-100">{d.user_name}</span>{" "}
          <span className={clsx(d.decision === "approve" ? "text-emerald-700 dark:text-emerald-400" : d.decision === "cancel" ? "text-zinc-500" : "text-rose-600")}>
            {d.label.toLowerCase()}
          </span>
          {d.step_title && <span className="text-zinc-500"> · этап «{d.step_title}»</span>}
          {d.created_at && <span className="text-zinc-400"> · {formatDateTime(d.created_at)}</span>}
          {d.comment && <div className="mt-0.5 whitespace-pre-line text-zinc-600 dark:text-zinc-300">{d.comment}</div>}
        </li>
      ))}
    </ul>
  );
}

// ---------------------------------------------------------------------------
// Окна
// ---------------------------------------------------------------------------

const DECIDE_TEXT = {
  approve: { title: "Согласовать", button: "Согласовать", hint: "Комментарий необязателен." },
  return: { title: "Вернуть на предыдущий этап", button: "Вернуть", hint: "Объясните, что нужно поправить — комментарий увидят согласующие предыдущего этапа и автор." },
  reject: { title: "Отклонить", button: "Отклонить", hint: "Согласование остановится и вернётся автору. Укажите причину." },
} as const;

function DecideModal({
  req,
  kind,
  prevTitle,
  onClose,
}: {
  req: ApprovalRequest;
  kind: "approve" | "return" | "reject";
  prevTitle?: string;
  onClose: () => void;
}) {
  const qc = useQueryClient();
  const toast = useToast();
  const [comment, setComment] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const t = DECIDE_TEXT[kind];
  const needComment = kind !== "approve";

  const send = useMutation({
    mutationFn: async () => (await api.post<ApprovalRequest>(`/api/approvals/${req.id}/decide`, { decision: kind, comment })).data,
    onSuccess: (r) => {
      invalidateApprovals(qc, req.entity_type, req.entity_id);
      toast.success(
        kind === "approve"
          ? r.status === "approved" ? "Согласовано — маршрут пройден" : "Согласовано"
          : kind === "return" ? `Возвращено на «${prevTitle ?? ""}»` : "Отклонено",
      );
      onClose();
    },
    onError: (e) => setErr(extractApiError(e).message),
  });

  return (
    <Modal open onClose={onClose} title={kind === "return" && prevTitle ? `Вернуть на «${prevTitle}»` : t.title} size="sm">
      <form
        className="space-y-4"
        onSubmit={(e) => {
          e.preventDefault();
          setErr(null);
          if (needComment && !comment.trim()) return setErr("Укажите причину");
          send.mutate();
        }}
      >
        <p className="text-[13px] text-zinc-600 dark:text-zinc-300">{req.entity_label}</p>
        <FormField label={needComment ? "Причина" : "Комментарий"} required={needComment} hint={t.hint}>
          <textarea className="input min-h-[96px]" value={comment} onChange={(e) => setComment(e.target.value)} maxLength={2000} autoFocus />
        </FormField>
        <FormError msg={err} />
        <div className="flex justify-end gap-2">
          <Button variant="ghost" onClick={onClose}>
            Отмена
          </Button>
          <Button type="submit" variant={kind === "reject" ? "danger" : "primary"} isLoading={send.isPending}>
            {t.button}
          </Button>
        </div>
      </form>
    </Modal>
  );
}

function StartModal({
  entityType,
  entityId,
  routes,
  canManage,
  onClose,
}: {
  entityType: ApprovalEntity;
  entityId: number;
  routes: ApprovalRoute[];
  canManage: boolean;
  onClose: () => void;
}) {
  const qc = useQueryClient();
  const toast = useToast();
  const [routeId, setRouteId] = useState<number | null>(routes.length === 1 ? routes[0].id : null);
  const [comment, setComment] = useState("");
  const [err, setErr] = useState<string | null>(null);

  const start = useMutation({
    mutationFn: async () =>
      (await api.post("/api/approvals/start", { entity_type: entityType, entity_id: entityId, route_id: routeId, comment })).data,
    onSuccess: () => {
      invalidateApprovals(qc, entityType, entityId);
      toast.success("Отправлено на согласование");
      onClose();
    },
    onError: (e) => setErr(extractApiError(e).message),
  });

  return (
    <Modal open onClose={onClose} title="Отправить на согласование" size="md">
      {routes.length === 0 ? (
        <div className="space-y-3 text-[13.5px]">
          <p>
            Нет маршрутов согласования для {entityType === "document" ? "документов" : "договоров"}.
            {canManage ? " Создайте маршрут — например, «Юристы → Финансы → Директор»." : " Попросите администратора создать маршрут."}
          </p>
          {canManage && (
            <Link to="/settings/approvals" className="btn-primary inline-flex">
              Настроить маршруты
            </Link>
          )}
        </div>
      ) : (
        <form
          className="space-y-4"
          onSubmit={(e) => {
            e.preventDefault();
            setErr(null);
            if (!routeId) return setErr("Выберите маршрут");
            start.mutate();
          }}
        >
          <fieldset className="space-y-2">
            <legend className="mb-1.5 text-[13px] font-medium">Маршрут</legend>
            {routes.map((r) => (
              <label
                key={r.id}
                className={clsx(
                  "flex cursor-pointer gap-3 rounded-lg border p-3 transition-colors",
                  routeId === r.id ? "border-brand-500 bg-brand-50/60 dark:bg-brand-500/10" : "border-zinc-200 hover:border-zinc-300 dark:border-zinc-700",
                )}
              >
                <input type="radio" name="route" className="mt-0.5" checked={routeId === r.id} onChange={() => setRouteId(r.id)} />
                <span className="min-w-0">
                  <span className="block text-[13.5px] font-medium">{r.name}</span>
                  <span className="block text-[12.5px] text-zinc-500">{r.steps.map((s) => s.title).join(" → ")}</span>
                </span>
              </label>
            ))}
          </fieldset>
          <FormField label="Комментарий для согласующих" hint="Необязательно: что важно проверить, сроки.">
            <textarea className="input min-h-[72px]" value={comment} onChange={(e) => setComment(e.target.value)} maxLength={2000} />
          </FormField>
          <FormError msg={err} />
          <div className="flex justify-end gap-2">
            <Button variant="ghost" onClick={onClose}>
              Отмена
            </Button>
            <Button type="submit" variant="primary" isLoading={start.isPending} leftIcon={<Send size={14} />}>
              Отправить
            </Button>
          </div>
        </form>
      )}
    </Modal>
  );
}
