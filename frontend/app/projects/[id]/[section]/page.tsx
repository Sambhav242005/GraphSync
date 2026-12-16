import { notFound } from "next/navigation";
import { Workspace } from "@/app/workspace";
import { fixtureProjects } from "@/lib/fixtures";
import { projectIdPattern } from "@/lib/workspace";
import { evidencePages, type EvidencePage } from "@/lib/evidence-pages";
import { studioPages, type StudioView } from "@/lib/studio-pages";

export const dynamic = "force-dynamic";

export default async function ProjectSection({ params, searchParams }: {
  params: Promise<{ id: string; section: string }>;
  searchParams: Promise<{ ref?: string | string[] }>;
}) {
  const { id, section } = await params;
  const { ref } = await searchParams;
  if (!projectIdPattern.test(id) || fixtureProjects().length) notFound();
  if (section !== "permissions" && !Object.hasOwn(evidencePages, section) && !Object.hasOwn(studioPages, section)) {
    notFound();
  }
  return <Workspace key={id} projectId={id.toLowerCase()} view={section as EvidencePage | StudioView | "permissions"}
    initialRef={typeof ref === "string" ? ref : undefined} />;
}
