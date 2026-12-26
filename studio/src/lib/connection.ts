import { useQuery } from "@tanstack/react-query";
import { keys, settings } from "@/api/project";

/** Where apps reach this project, and the key they send. */
export function useConnection() {
  const project = useQuery({ ...settings, staleTime: 300_000 });
  const all = useQuery({ ...keys, staleTime: 300_000 });
  return { url: (project.data?.public_url || location.origin).replace(/\/$/, ""), key: all.data?.find((one) => one.kind === "publishable")?.shown };
}
