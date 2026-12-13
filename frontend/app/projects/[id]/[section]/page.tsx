import { notFound } from "next/navigation";
import { Workspace } from "@/app/workspace";
import { fixtureProjects } from "@/lib/fixtures";
import { projectIdPattern } from "@/lib/workspace";
import { evidencePages, type EvidencePage } from "@/lib/evidence-pages";

export const dynamic = "force-dynamic";

export default async function ProjectSection({ params }: { params: Promise<{ id: string; section: string }> }) {
  const { id, section } = await params;
  if (!Object.hasOwn(evidencePages, section) || !projectIdPattern.test(id) || fixtureProjects().length) notFound();
  return <Workspace key={id} projectId={id.toLowerCase()} view={section as EvidencePage} />;
}
