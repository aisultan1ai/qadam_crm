/**
 * Настройки компании → «Маршруты согласования»: шаблоны цепочек «Юристы → Финансы → Директор».
 * Этап назначается на сотрудника, роль, отдел или руководителя автора; правило — «достаточно одного»
 * или «нужны все»; срок этапа в днях (после него согласующим приходит напоминание).
 * Правка маршрута не меняет уже идущие согласования.
 */
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowDown, ArrowUp, GitBranch, Pencil, Plus, Trash2, X } from "lucide-react";
import clsx from "clsx";

import { api, extractApiError } from "@/api/client";
import { EmptyState, FormError, Modal } from "@/components/ui";
import { Button } from "@/components/lib/Button";
import { FormField } from "@/components/lib/FormField";
import { useToast } from "@/components/Toast";
import { useConfirm } from "@/components/Confirm";
import { useAuth } from "@/store/auth";
import type { ApprovalRoute, RouteStep } from "@/hooks/useApprovals";

type Options = {
  users: { id: number; name: string }[];
  roles: { id: number; name: string }[];
  departments: { id: number; name: string }[];
  assignee_types: Record<RouteStep["assignee_type"], string>;
  rules: Record<RouteStep["rule"], string>;
  applies_to: Record<ApprovalRoute["applies_to"], string>;
};

type StepDraft = { title: string; assignee_type: RouteStep["assignee_type"]; assignee_id: number | null; rule: RouteStep["rule"]; due_days: string };
type Draft = { name: string; applies_to: ApprovalRoute["applies_to"]; is_active: boolean; steps: StepDraft[] };

const APPLIES_LABEL: Record<ApprovalRoute["applies_to"], string> = { any: "Документы и договоры", document: "Документы", contract: "Договоры" };

const emptyStep = (): StepDraft => ({ title: "", assignee_type: "role", assignee_id: null, rule: "any", due_days: "" });

export default function ApprovalRoutes() {
  const { can, me } = useAuth();
  const canManage = can("approvals.manage_routes") || !!me?.current_tenant?.is_owner;
  const qc = useQueryClient();
  const toast = useToast();
  const confirm = useConfirm();
  const [editing, setEditing] = useState<ApprovalRoute | "new" | null>(null);

  const { data: routes, isPending } = useQuery({
    queryKey: ["approvals", "routes"],
    queryFn: async () => (await api.get<ApprovalRoute[]>("/api/approvals/routes")).data,
  });

  const del = useMutation({
    mutationFn: (id: number) => api.delete(`/api/approvals/routes/${id}`),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["approvals"] });
      toast.success("Маршрут удалён");
    },
    onError: (e) => toast.error("Не удалось удалить", extractApiError(e).message),
  });

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <p className="max-w-2xl text-[13.5px] text-zinc-600 dark:text-zinc-300">
          Маршрут — цепочка этапов, по которой документ или договор проходит согласование. Этапы идут строго по очереди:
          пока не согласует текущий этап, следующий не может принять решение. Отправить на согласование можно из карточки
          документа или договора.
        </p>
        {canManage && (
          <Button leftIcon={<Plus size={14} />} onClick={() => setEditing("new")}>
            Новый маршрут
          </Button>
        )}
      </div>

      {isPending ? (
        <div className="h-24 animate-pulse rounded-xl bg-zinc-100 dark:bg-zinc-800/60" />
      ) : !routes || routes.length === 0 ? (
        <EmptyState
          icon={<GitBranch size={28} />}
          title="Маршрутов пока нет"
          description="Например: «Юристы → Финансы → Директор». Этап можно назначить на роль, отдел, конкретного сотрудника или руководителя автора."
          action={canManage ? <Button onClick={() => setEditing("new")}>Создать маршрут</Button> : undefined}
        />
      ) : (
        <ul className="space-y-2.5">
          {routes.map((r) => (
            <li key={r.id} className={clsx("card p-4", !r.is_active && "opacity-70")}>
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-[14px] font-semibold">{r.name}</span>
                    <span className="chip bg-zinc-100 text-zinc-600 dark:bg-white/5 dark:text-zinc-300">{APPLIES_LABEL[r.applies_to]}</span>
                    {!r.is_active && <span className="chip bg-amber-50 text-amber-700 dark:bg-amber-500/15 dark:text-amber-300">Выключен</span>}
                  </div>
                  <ol className="mt-2 flex flex-wrap items-center gap-1.5 text-[12.5px]">
                    {r.steps.map((s, i) => (
                      <li key={i} className="flex items-center gap-1.5">
                        {i > 0 && <span aria-hidden className="text-zinc-400">→</span>}
                        <span className="rounded-md bg-zinc-100 px-2 py-0.5 dark:bg-white/5">
                          <span className="font-medium">{s.title}</span>
                          <span className="text-zinc-500">
                            {" "}· {s.assignee_label}
                            {s.assignee_type !== "user" && s.assignee_type !== "manager" && s.rule === "all" ? " · нужны все" : ""}
                            {s.due_days ? ` · ${s.due_days} дн.` : ""}
                          </span>
                        </span>
                      </li>
                    ))}
                  </ol>
                </div>
                {canManage && (
                  <div className="flex gap-1">
                    <Button size="sm" variant="ghost" leftIcon={<Pencil size={13} />} onClick={() => setEditing(r)}>
                      Изменить
                    </Button>
                    <Button
                      size="sm"
                      variant="ghost"
                      className="text-rose-600"
                      aria-label={`Удалить маршрут «${r.name}»`}
                      onClick={() =>
                        confirm({
                          title: "Удалить маршрут?",
                          message: `«${r.name}» больше нельзя будет выбрать. Идущие и завершённые согласования по нему сохранятся.`,
                          danger: true,
                          confirmLabel: "Удалить",
                          onConfirm: () => del.mutateAsync(r.id),
                        })
                      }
                    >
                      <Trash2 size={14} />
                    </Button>
                  </div>
                )}
              </div>
            </li>
          ))}
        </ul>
      )}

      {editing && <RouteModal route={editing === "new" ? null : editing} onClose={() => setEditing(null)} />}
    </div>
  );
}

function RouteModal({ route, onClose }: { route: ApprovalRoute | null; onClose: () => void }) {
  const qc = useQueryClient();
  const toast = useToast();
  const [err, setErr] = useState<string | null>(null);
  const [d, setD] = useState<Draft>(() =>
    route
      ? {
          name: route.name,
          applies_to: route.applies_to,
          is_active: route.is_active,
          steps: route.steps.map((s) => ({ ...s, due_days: s.due_days ? String(s.due_days) : "" })),
        }
      : { name: "", applies_to: "any", is_active: true, steps: [emptyStep()] },
  );
  const { data: opts } = useQuery({
    queryKey: ["approvals", "assignee-options"],
    queryFn: async () => (await api.get<Options>("/api/approvals/assignee-options")).data,
  });

  const setStep = (i: number, patch: Partial<StepDraft>) =>
    setD((x) => ({ ...x, steps: x.steps.map((s, j) => (j === i ? { ...s, ...patch } : s)) }));
  const move = (i: number, dir: -1 | 1) =>
    setD((x) => {
      const steps = [...x.steps];
      [steps[i], steps[i + dir]] = [steps[i + dir], steps[i]];
      return { ...x, steps };
    });

  const save = useMutation({
    mutationFn: async () => {
      const body = {
        name: d.name.trim(),
        applies_to: d.applies_to,
        is_active: d.is_active,
        steps: d.steps.map((s) => ({
          title: s.title.trim(),
          assignee_type: s.assignee_type,
          assignee_id: s.assignee_type === "manager" ? null : s.assignee_id,
          rule: s.assignee_type === "user" || s.assignee_type === "manager" ? "any" : s.rule,
          due_days: s.due_days.trim() ? Number(s.due_days) : null,
        })),
      };
      return route ? api.put(`/api/approvals/routes/${route.id}`, body) : api.post("/api/approvals/routes", body);
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["approvals"] });
      toast.success(route ? "Маршрут сохранён" : "Маршрут создан");
      onClose();
    },
    onError: (e) => setErr(extractApiError(e).message),
  });

  const choices = (t: RouteStep["assignee_type"]) =>
    t === "user" ? opts?.users ?? [] : t === "role" ? opts?.roles ?? [] : t === "department" ? opts?.departments ?? [] : [];

  return (
    <Modal open onClose={onClose} title={route ? "Маршрут согласования" : "Новый маршрут согласования"} size="xl">
      <form
        className="space-y-4"
        onSubmit={(e) => {
          e.preventDefault();
          setErr(null);
          if (!d.name.trim()) return setErr("Укажите название маршрута");
          const bad = d.steps.findIndex((s) => !s.title.trim() || (s.assignee_type !== "manager" && !s.assignee_id));
          if (bad >= 0) return setErr(`Этап ${bad + 1}: укажите название и кто согласует`);
          if (d.steps.some((s) => s.due_days.trim() && !(Number(s.due_days) >= 1 && Number(s.due_days) <= 90)))
            return setErr("Срок этапа — от 1 до 90 дней");
          save.mutate();
        }}
      >
        <div className="grid gap-3 sm:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]">
          <FormField label="Название" required>
            <input className="input" value={d.name} onChange={(e) => setD({ ...d, name: e.target.value })} maxLength={200} placeholder="Например, «Договор поставки»" autoFocus />
          </FormField>
          <FormField label="Для чего">
            <select className="input" value={d.applies_to} onChange={(e) => setD({ ...d, applies_to: e.target.value as Draft["applies_to"] })}>
              {(Object.keys(APPLIES_LABEL) as Draft["applies_to"][]).map((k) => (
                <option key={k} value={k}>
                  {APPLIES_LABEL[k]}
                </option>
              ))}
            </select>
          </FormField>
        </div>

        <fieldset className="space-y-2">
          <legend className="mb-1 text-[13px] font-medium">Этапы по порядку</legend>
          {d.steps.map((s, i) => (
            <div key={i} className="rounded-lg border border-zinc-200 p-3 dark:border-zinc-700">
              <div className="mb-2 flex items-center justify-between gap-2">
                <span className="text-[12.5px] font-semibold text-zinc-500">Этап {i + 1}</span>
                <div className="flex gap-0.5">
                  <Button size="icon" variant="ghost" aria-label="Выше" disabled={i === 0} onClick={() => move(i, -1)}>
                    <ArrowUp size={14} />
                  </Button>
                  <Button size="icon" variant="ghost" aria-label="Ниже" disabled={i === d.steps.length - 1} onClick={() => move(i, 1)}>
                    <ArrowDown size={14} />
                  </Button>
                  <Button
                    size="icon"
                    variant="ghost"
                    aria-label={`Удалить этап ${i + 1}`}
                    disabled={d.steps.length === 1}
                    onClick={() => setD((x) => ({ ...x, steps: x.steps.filter((_, j) => j !== i) }))}
                  >
                    <X size={14} />
                  </Button>
                </div>
              </div>
              <div className="grid gap-2 md:grid-cols-[minmax(0,1.2fr)_minmax(0,1fr)_minmax(0,1.3fr)]">
                <FormField label="Название этапа" required>
                  <input className="input" value={s.title} onChange={(e) => setStep(i, { title: e.target.value })} maxLength={200} placeholder="Юристы" />
                </FormField>
                <FormField label="Кто согласует">
                  <select
                    className="input"
                    value={s.assignee_type}
                    onChange={(e) => setStep(i, { assignee_type: e.target.value as StepDraft["assignee_type"], assignee_id: null })}
                  >
                    <option value="role">Роль</option>
                    <option value="department">Отдел</option>
                    <option value="user">Сотрудник</option>
                    <option value="manager">Руководитель автора</option>
                  </select>
                </FormField>
                {s.assignee_type === "manager" ? (
                  <div className="self-end pb-2 text-[12.5px] text-zinc-500">Руководитель того, кто отправил на согласование</div>
                ) : (
                  <FormField label={s.assignee_type === "user" ? "Сотрудник" : s.assignee_type === "role" ? "Роль" : "Отдел"} required>
                    <select className="input" value={s.assignee_id ?? ""} onChange={(e) => setStep(i, { assignee_id: e.target.value ? Number(e.target.value) : null })}>
                      <option value="">Выберите…</option>
                      {choices(s.assignee_type).map((o) => (
                        <option key={o.id} value={o.id}>
                          {o.name}
                        </option>
                      ))}
                    </select>
                  </FormField>
                )}
              </div>
              <div className="mt-2 grid gap-2 sm:grid-cols-2">
                {(s.assignee_type === "role" || s.assignee_type === "department") && (
                  <FormField label="Правило">
                    <select className="input" value={s.rule} onChange={(e) => setStep(i, { rule: e.target.value as StepDraft["rule"] })}>
                      <option value="any">Достаточно одного</option>
                      <option value="all">Нужны все</option>
                    </select>
                  </FormField>
                )}
                <FormField label="Срок этапа, дней" hint="После срока согласующим придёт напоминание">
                  <input className="input" inputMode="numeric" value={s.due_days} onChange={(e) => setStep(i, { due_days: e.target.value.replace(/\D/g, "") })} placeholder="Без срока" />
                </FormField>
              </div>
            </div>
          ))}
          {d.steps.length < 15 && (
            <Button variant="secondary" size="sm" leftIcon={<Plus size={14} />} onClick={() => setD((x) => ({ ...x, steps: [...x.steps, emptyStep()] }))}>
              Добавить этап
            </Button>
          )}
        </fieldset>

        <label className="flex items-center gap-2 text-[13.5px]">
          <input type="checkbox" checked={d.is_active} onChange={(e) => setD({ ...d, is_active: e.target.checked })} />
          Маршрут доступен для выбора
        </label>
        <FormError msg={err} />
        <div className="flex justify-end gap-2">
          <Button variant="ghost" onClick={onClose}>
            Отмена
          </Button>
          <Button type="submit" isLoading={save.isPending}>
            Сохранить
          </Button>
        </div>
      </form>
    </Modal>
  );
}
