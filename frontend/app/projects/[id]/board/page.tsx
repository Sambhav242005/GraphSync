import { notFound } from "next/navigation";
import { Workspace } from "@/app/workspace";
import { fixtureProjects } from "@/lib/fixtures";

export const dynamic = "force-dynamic";

export default async function BoardPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const projects = fixtureProjects();
  const selected = projects.find(({ project }) => project.id === id);
  if (!selected) notFound();
  return <Workspace projects={projects} selected={selected} />;
}
