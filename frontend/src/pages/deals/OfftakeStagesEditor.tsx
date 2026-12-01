/**
 * Настройки offtake → «Стадии»: компания сама ведёт свою воронку.
 * Добавить, переименовать, переставить, удалить стадию (контракты удаляемой — перенести в другую),
 * вероятность по стадии и правило документа: «без него нельзя» (переход блокируется) или
 * «предупреждать» (переход разрешён, контракт подсвечивается «Нет NDA»).
 * «Подписан» и «Отказ» есть всегда — их можно только переименовать.
 */
import { useMemo, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { ArrowDown, ArrowUp, FileText, Pencil, Plus, Trash2 } from "lucide-react";
import clsx from "clsx";

import { api, extractApiError } from "@/api/client";
import { Button } from "@/components/lib/Button";
import { NumberInput } from "@/components/lib/NumberInput";
import { FormError } from "@/components/ui";
import { useToast } from "@/components/Toast";
import type { OfftakeSettings, OfftakeStageDef } from "@/hooks/useOfftake";

type Row = { key: string | null; tmp: string; label: string; probability: number; doc_kind: string | null; doc_mode: "block" | "warn"; deals_count: number; kind: OfftakeStageDef["kind"] };

const toRows = (stages: OfftakeStageDef[]): Row[] =>
  stages.map((s) => ({ ...s, tmp: s.key, doc_kind: s.doc_kind ?? null }));

export function OfftakeStagesEditor({ settings, canEdit }: { settings: OfftakeSettings; canEdit: boolean }) {
  const qc = useQueryClient();
  const toast = useToast();
  const original = settings.stages;
  const [rows, setRows] = useState<Row[]>(() => toRows(original));
  const [moves, setMoves] = useState<Record<string, string>>({});
  const [err, setErr] = useState<string | null>(null);
  // Сначала — список для чтения; редактор открывается кнопкой «Изменить»
  const [editing, setEditing] = useState(false);

  const open = rows.filter((r) => r.kind === "open");
  const final = rows.filter((r) => r.kind !== "open");
  const removed = useMemo(
    () => original.filter((s) => s.kind === "open" && !rows.some((r) => r.key === s.key)),
    [original, rows],
  );
  const removedWithDeals = removed.filter((s) => s.deals_count > 0);
  const dirty = JSON.stringify(toRows(original).map(strip)) !== JSON.stringify(rows.map(strip));

  const setRow = (tmp: string, patch: Partial<Row>) => setRows((rs) => rs.map((r) => (r.tmp === tmp ? { ...r, ...patch } : r)));
  const move = (tmp: string, dir: -1 | 1) =>
    setRows((rs) => {
      const o = rs.filter((r) => r.kind === "open");
      const i = o.findIndex((r) => r.tmp === tmp);
      const j = i + dir;
      if (j < 0 || j >= o.length) return rs;
      [o[i], o[j]] = [o[j], o[i]];
      return [...o, ...rs.filter((r) => r.kind !== "open")];
    });
  const add = () =>
    setRows((rs) => {
      const o = rs.filter((r) => r.kind === "open");
      const last = o[o.length - 1];
      const tmp = `new-${Date.now()}`;
      return [
        ...o,
        { key: null, tmp, label: "", probability: Math.min(95, (last?.probability ?? 0) + 5), doc_kind: null, doc_mode: "block", deals_count: 0, kind: "open" },
        ...rs.filter((r) => r.kind !== "open"),
      ];
    });

  const save = useMutation({
    mutationFn: async () =>
      (
        await api.put<OfftakeSettings>("/api/deals/offtake/stages", {
          stages: rows.map((r) => ({ key: r.key, label: r.label.trim(), probability: r.probability, doc_kind: r.doc_kind, doc_mode: r.doc_mode })),
          moves,
        })
      ).data,
    onSuccess: (s) => {
      qc.setQueryData(["offtake-settings"], s);
      qc.invalidateQueries({ queryKey: ["deals"] });
      qc.invalidateQueries({ queryKey: ["deal"] });
      setRows(toRows(s.stages));
      setMoves({});
      setEditing(false);
      toast.success("Стадии сохранены");
    },
    onError: (e) => setErr(extractApiError(e).message),
  });

  const submit = () => {
    setErr(null);
    if (rows.some((r) => !r.label.trim())) return setErr("У каждой стадии должно быть название");
    const miss = removedWithDeals.find((s) => !moves[s.key]);
    if (miss) return setErr(`Выберите, куда перенести контракты стадии «${miss.label}»`);
    save.mutate();
  };

  const docOptions = Object.entries(settings.doc_kinds);
  const targets = rows.filter((r) => r.key && r.kind !== "lost");

  if (!editing) {
    const openStages = original.filter((s) => s.kind === "open");
    return (
      <div className="space-y-3">
        <ol className="divide-y divide-zinc-100 rounded-lg border border-zinc-200 dark:divide-zinc-800 dark:border-zinc-700">
          {original.map((s) => {
            const n = s.kind === "open" ? openStages.indexOf(s) + 1 : null;
            return (
              <li key={s.key} className="flex flex-wrap items-center gap-x-3 gap-y-1 px-3 py-2 text-[13.5px]">
                <span className="w-5 text-right tabular-nums text-zinc-400">{n ? `${n}.` : ""}</span>
                <span
                  className={clsx(
                    "min-w-0 flex-1 font-medium",
                    s.kind === "won" && "text-emerald-700 dark:text-emerald-400",
                    s.kind === "lost" && "text-zinc-500",
                  )}
                >
                  {s.label}
                </span>
                {s.doc_kind && (
                  <span
                    className={clsx(
                      "inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[12px]",
                      s.doc_mode === "block"
                        ? "bg-zinc-100 text-zinc-700 dark:bg-white/5 dark:text-zinc-300"
                        : "bg-amber-50 text-amber-800 dark:bg-amber-500/15 dark:text-amber-300",
                    )}
                    title={s.doc_mode === "block" ? "Без документа перейти нельзя" : "Перейти можно, контракт подсветится «нет документа»"}
                  >
                    <FileText size={12} />
                    {settings.doc_kinds[s.doc_kind] ?? s.doc_kind} · {s.doc_mode === "block" ? "обязателен" : "подсветить"}
                  </span>
                )}
                {s.deals_count > 0 && <span className="text-[12px] tabular-nums text-zinc-400">{s.deals_count} шт.</span>}
                <span className="w-12 text-right tabular-nums text-zinc-500">{s.probability} %</span>
              </li>
            );
          })}
        </ol>
        {canEdit ? (
          <Button size="sm" variant="secondary" leftIcon={<Pencil size={13} />} onClick={() => setEditing(true)}>
            Изменить стадии
          </Button>
        ) : (
          <p className="text-xs text-zinc-500">Менять стадии может сотрудник с правом «Управление справочниками».</p>
        )}
      </div>
    );
  }

  return (
    <div className="space-y-3">
      <ol className="space-y-2">
        {open.map((r, i) => (
          <li key={r.tmp} className="rounded-lg border border-zinc-200 p-2.5 dark:border-zinc-700">
            <div className="flex flex-wrap items-center gap-2">
              <span className="w-5 text-right text-[12.5px] tabular-nums text-zinc-400">{i + 1}.</span>
              <input
                className="input min-w-[180px] flex-1"
                aria-label={`Название стадии ${i + 1}`}
                value={r.label}
                maxLength={100}
                disabled={!canEdit}
                placeholder="Название стадии"
                onChange={(e) => setRow(r.tmp, { label: e.target.value })}
              />
              <label className="flex items-center gap-1 text-[12.5px] text-zinc-500">
                <NumberInput
                  className="!w-16"
                  aria-label={`Вероятность стадии ${i + 1}, %`}
                  min={0}
                  max={100}
                  value={r.probability}
                  disabled={!canEdit}
                  onChange={(n) => n != null && setRow(r.tmp, { probability: n })}
                />
                %
              </label>
              {canEdit && (
                <div className="flex">
                  <Button size="icon" variant="ghost" aria-label="Выше" disabled={i === 0} onClick={() => move(r.tmp, -1)}>
                    <ArrowUp size={14} />
                  </Button>
                  <Button size="icon" variant="ghost" aria-label="Ниже" disabled={i === open.length - 1} onClick={() => move(r.tmp, 1)}>
                    <ArrowDown size={14} />
                  </Button>
                  <Button
                    size="icon"
                    variant="ghost"
                    className="text-rose-600"
                    aria-label={`Удалить стадию «${r.label || i + 1}»`}
                    disabled={open.length === 1}
                    onClick={() => setRows((rs) => rs.filter((x) => x.tmp !== r.tmp))}
                  >
                    <Trash2 size={14} />
                  </Button>
                </div>
              )}
            </div>
            <div className="mt-2 flex flex-wrap items-center gap-2 pl-7 text-[12.5px]">
              <span className="text-zinc-500">Документ для входа:</span>
              <select
                className="input !h-8 !w-auto !py-0 text-[12.5px]"
                value={r.doc_kind ?? ""}
                disabled={!canEdit}
                aria-label={`Документ для стадии ${i + 1}`}
                onChange={(e) => setRow(r.tmp, { doc_kind: e.target.value || null })}
              >
                <option value="">не нужен</option>
                {docOptions.map(([k, v]) => (
                  <option key={k} value={k}>
                    {v}
                  </option>
                ))}
              </select>
              {r.doc_kind && (
                <select
                  className={clsx("input !h-8 !w-auto !py-0 text-[12.5px]", r.doc_mode === "warn" && "text-amber-700 dark:text-amber-300")}
                  value={r.doc_mode}
                  disabled={!canEdit}
                  aria-label={`Правило документа для стадии ${i + 1}`}
                  onChange={(e) => setRow(r.tmp, { doc_mode: e.target.value as Row["doc_mode"] })}
                >
                  <option value="block">без него нельзя</option>
                  <option value="warn">можно, но подсветить «нет документа»</option>
                </select>
              )}
              {r.deals_count > 0 && <span className="ml-auto text-zinc-400">контрактов: {r.deals_count}</span>}
            </div>
          </li>
        ))}
      </ol>

      {canEdit && open.length < 20 && (
        <Button size="sm" variant="secondary" leftIcon={<Plus size={14} />} onClick={add}>
          Добавить стадию
        </Button>
      )}

      <div className="space-y-2 border-t border-zinc-100 pt-3 dark:border-zinc-800">
        {final.map((r) => (
          <div key={r.tmp} className="flex flex-wrap items-center gap-2">
            <span className={clsx("w-20 text-[12.5px] font-medium", r.kind === "won" ? "text-emerald-700 dark:text-emerald-400" : "text-zinc-500")}>
              {r.kind === "won" ? "Выигрыш" : "Проигрыш"}
            </span>
            <input
              className="input min-w-[180px] flex-1"
              aria-label={r.kind === "won" ? "Название стадии выигрыша" : "Название стадии проигрыша"}
              value={r.label}
              maxLength={100}
              disabled={!canEdit}
              onChange={(e) => setRow(r.tmp, { label: e.target.value })}
            />
            <span className="w-16 text-[12.5px] tabular-nums text-zinc-500">{r.kind === "won" ? "100 %" : "0 %"}</span>
          </div>
        ))}
        <p className="text-xs text-zinc-500">
          «Выигрыш» и «Проигрыш» есть всегда: по ним считаются подписанные объёмы и причины отказов. Их можно переименовать, но не удалить.
        </p>
      </div>

      {removedWithDeals.length > 0 && (
        <div className="space-y-2 rounded-lg border border-amber-200 bg-amber-50/60 p-3 text-[13px] dark:border-amber-800/60 dark:bg-amber-950/20">
          <div className="font-medium">Куда перенести контракты удаляемых стадий</div>
          {removedWithDeals.map((s) => (
            <div key={s.key} className="flex flex-wrap items-center gap-2">
              <span>
                «{s.label}» — {s.deals_count} шт. →
              </span>
              <select
                className="input !h-8 !w-auto !py-0 text-[13px]"
                value={moves[s.key] ?? ""}
                aria-label={`Куда перенести контракты стадии «${s.label}»`}
                onChange={(e) => setMoves((m) => ({ ...m, [s.key]: e.target.value }))}
              >
                <option value="">Выберите стадию…</option>
                {targets.map((t) => (
                  <option key={t.key!} value={t.key!}>
                    {t.label}
                  </option>
                ))}
              </select>
            </div>
          ))}
        </div>
      )}

      <FormError msg={err} />
      <div className="flex gap-2">
        {dirty && (
          <Button isLoading={save.isPending} onClick={submit}>
            Сохранить стадии
          </Button>
        )}
        <Button
          variant="ghost"
          onClick={() => {
            setRows(toRows(original));
            setMoves({});
            setErr(null);
            setEditing(false);
          }}
        >
          {dirty ? "Отменить" : "Готово"}
        </Button>
      </div>
    </div>
  );
}

function strip(r: Row) {
  return [r.key, r.label, r.probability, r.doc_kind, r.doc_mode];
}
