"use client";

/**
 * Small react-router-dom stand-in on top of the Next.js App Router.
 *
 * The CRM SPA was written against react-router v6. To keep the ported
 * components close to the source, they import Link / NavLink / useNavigate /
 * useSearchParams from here instead. Old SPA paths ("/respond", "/sequencing",
 * "/admin", ...) are mapped to the new /admin/* routes by `mapPath`.
 */
import * as React from "react";
import NextLink from "next/link";
import { usePathname, useRouter, useSearchParams as useNextSearchParams } from "next/navigation";

import { mapPath } from "./paths";

export { mapPath };

type To = string | { pathname?: string; search?: string };

function toHref(to: To): string {
  if (typeof to === "string") return mapPath(to);
  const search = to.search ? (to.search.startsWith("?") ? to.search : `?${to.search}`) : "";
  return mapPath(`${to.pathname ?? window.location.pathname}${search}`);
}

type AnchorProps = Omit<React.AnchorHTMLAttributes<HTMLAnchorElement>, "href">;

export function Link({ to, ...rest }: AnchorProps & { to: To }) {
  return <NextLink href={toHref(to)} {...rest} />;
}

export function NavLink({
  to,
  end,
  className,
  onClick,
  children,
}: {
  to: string;
  end?: boolean;
  className?: string;
  onClick?: () => void;
  children: React.ReactNode | ((s: { isActive: boolean }) => React.ReactNode);
}) {
  const pathname = usePathname() ?? "";
  const href = mapPath(to);
  const base = href.split("?")[0];
  const isActive = end ? pathname === base : pathname === base || pathname.startsWith(base + "/");
  return (
    <NextLink href={href} className={className} onClick={onClick} aria-current={isActive ? "page" : undefined}>
      {typeof children === "function" ? children({ isActive }) : children}
    </NextLink>
  );
}

export function useNavigate() {
  const router = useRouter();
  return React.useCallback(
    (to: To, opts?: { replace?: boolean }) => {
      const href = toHref(to);
      if (opts?.replace) router.replace(href);
      else router.push(href);
    },
    [router]
  );
}

type ParamsInit = URLSearchParams | string | Record<string, string>;
type SetParams = (
  next: ParamsInit | ((prev: URLSearchParams) => ParamsInit),
  opts?: { replace?: boolean }
) => void;

/**
 * react-router's `[params, setParams]` tuple. Updates go through
 * window.history (Next >= 14.1 syncs that with useSearchParams), so a second
 * functional update in the same tick sees the first one.
 */
export function useSearchParams(): [URLSearchParams, SetParams] {
  const nextParams = useNextSearchParams();
  const params = React.useMemo(
    () => new URLSearchParams(nextParams?.toString() ?? ""),
    [nextParams]
  );
  const setParams = React.useCallback<SetParams>((next, opts) => {
    const prev = new URLSearchParams(window.location.search);
    const value = typeof next === "function" ? next(prev) : next;
    const s = new URLSearchParams(value as ParamsInit).toString();
    const url = `${window.location.pathname}${s ? `?${s}` : ""}`;
    if (opts?.replace) window.history.replaceState(null, "", url);
    else window.history.pushState(null, "", url);
  }, []);
  return [params, setParams];
}
