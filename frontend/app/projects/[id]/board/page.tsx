import { notFound } from "next/navigation";
import { Workspace } from "@/app/workspace";
import { fixtureProjects } from "@/lib/fixtures";
import { projectIdPattern } from "@/lib/workspace";

export const dynamic = "force-dynamic";

export default async function BoardPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const fixtures = fixtureProjects();
  if (!projectIdPattern.test(id) || (fixtures.length && !fixtures.some(({ project }) => project.id === id))) {
    notFound();
  }
  return <Workspace key={id} projectId={id.toLowerCase()} fixtures={fixtures.length ? fixtures : undefined} />;
}
