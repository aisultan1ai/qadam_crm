/**
 * Поле «Согласование» в формах создания договора и загрузки документа:
 * «Не отправлять» или маршрут (+ комментарий). После сохранения запись сразу уходит первому этапу.
 * Поле не показывается, если маршрутов для этого вида записей нет или у сотрудника нет права отправлять.
 */
import { useQuery, type QueryClient } from "@tanstack/react-query";

import { api, extractApiError } from "@/api/client";
import { FormField } from "@/components/lib/FormField";
import { useAuth } from "@/store/auth";
import { invalidateApprovals, type ApprovalEntity, type ApprovalRoute } from "@/hooks/useApprovals";

export type ApprovalChoice = { routeId: number | null; comment: string };
export const NO_APPROVAL: ApprovalChoice = { routeId: null, comment: "" };

/** Активные маршруты для документов или договоров — только если сотрудник может отправлять такие записи. */
export function useStartableRoutes(entityType: ApprovalEntity) {
  const allowed = useAuth((s) =>
    !!s.me?.current_tenant?.is_owner || (entityType === "contract" ? s.can("contracts.update") : s.can("files.upload")),
  );
  const { data } = useQuery({
    queryKey: ["approvals", "routes", entityType],
    queryFn: async () => (await api.get<ApprovalRoute[]>("/api/approvals/routes", { params: { entity_type: entityType } })).data,
    enabled: allowed,
    staleTime: 60_000,
  });
  return allowed ? data ?? [] : [];
}

export function ApprovalOnCreate({
  entityType,
  value,
  onChange,
}: {
  entityType: ApprovalEntity;
  value: ApprovalChoice;
  onChange: (v: ApprovalChoice) => void;
}) {
  const routes = useStartableRoutes(entityType);
  if (routes.length === 0) return null;
  const chosen = routes.find((r) => r.id === value.routeId);
  return (
    <div className="space-y-2 rounded-lg border border-zinc-200 p-3 dark:border-zinc-700">
      <FormField label="Согласование" htmlFor={`appr-${entityType}`}>
        <select
          id={`appr-${entityType}`}
          className="input"
          value={value.routeId ?? ""}
          onChange={(e) => onChange({ ...value, routeId: e.target.value ? Number(e.target.value) : null })}
        >
          <option value="">Не отправлять</option>
          {routes.map((r) => (
            <option key={r.id} value={r.id}>
              {r.name}
            </option>
          ))}
        </select>
      </FormField>
      {chosen && (
        <>
          <p className="text-[12.5px] text-zinc-500">{chosen.steps.map((s) => s.title).join(" → ")}</p>
          <FormField label="Комментарий для согласующих">
            <textarea
              className="input min-h-[60px]"
              value={value.comment}
              maxLength={2000}
              onChange={(e) => onChange({ ...value, comment: e.target.value })}
              placeholder="Необязательно: что важно проверить, сроки"
            />
          </FormField>
        </>
      )}
    </div>
  );
}

/**
 * Запустить выбранный маршрут для только что созданной записи.
 * Возвращает текст ошибки (запись при этом уже создана) или null.
 */
export async function startApprovalAfterCreate(
  qc: QueryClient,
  entityType: ApprovalEntity,
  entityId: number,
  choice: ApprovalChoice,
): Promise<string | null> {
  if (!choice.routeId) return null;
  try {
    await api.post("/api/approvals/start", {
      entity_type: entityType,
      entity_id: entityId,
      route_id: choice.routeId,
      comment: choice.comment.trim() || null,
    });
    invalidateApprovals(qc, entityType, entityId);
    return null;
  } catch (e) {
    return extractApiError(e).message;
  }
}
