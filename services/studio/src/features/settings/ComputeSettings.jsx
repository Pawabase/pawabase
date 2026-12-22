import { Compute as ComputePage } from "@/features/settings/components/compute";

/** This project's compute: the server (or shared database) it runs on, its CPU, memory, disk and network over time, and room to grow. */
export default function ComputeSettings({ project, tab }) {
  return (
    <div className="mx-auto w-full max-w-[1040px] pb-10">
      <ComputePage project={project} initialTab={tab} />
    </div>
  );
}
