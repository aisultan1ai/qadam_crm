/**
 * Целое число в поле ввода, которое можно стереть и набрать заново.
 *
 * Обычный <input type="number" value={n}> с `Number(v) || 0` не даёт очистить поле (сразу возвращается 0)
 * и дописывает цифры к нулю («056»). Здесь, пока человек печатает, в поле — его текст как есть;
 * число уходит наружу, как только текст стал числом; при уходе из поля показывается итоговое значение.
 * Пустое поле: onChange(null), если allowEmpty, иначе при уходе из поля возвращается прежнее значение.
 */
import { useState, type InputHTMLAttributes } from "react";
import clsx from "clsx";

type Props = Omit<InputHTMLAttributes<HTMLInputElement>, "value" | "onChange" | "type" | "min" | "max"> & {
  value: number | null | undefined;
  onChange: (value: number | null) => void;
  min?: number;
  max?: number;
  allowEmpty?: boolean;
};

export function NumberInput({ value, onChange, min, max, allowEmpty = false, className, onBlur, onFocus, ...rest }: Props) {
  const [text, setText] = useState<string | null>(null);
  const negative = min == null || min < 0;
  const clamp = (n: number) => Math.min(max ?? Infinity, Math.max(min ?? -Infinity, n));

  return (
    <input
      {...rest}
      type="text"
      inputMode="numeric"
      className={clsx("input tabular-nums", className)}
      value={text ?? (value == null ? "" : String(value))}
      onFocus={(e) => {
        setText(value == null ? "" : String(value));
        onFocus?.(e);
      }}
      onChange={(e) => {
        const raw = e.target.value.trim();
        if (!(negative ? /^-?\d*$/ : /^\d*$/).test(raw)) return;
        setText(raw);
        if (raw === "" || raw === "-") {
          if (allowEmpty) onChange(null);
          return;
        }
        onChange(clamp(Number(raw)));
      }}
      onBlur={(e) => {
        setText(null);
        onBlur?.(e);
      }}
    />
  );
}
