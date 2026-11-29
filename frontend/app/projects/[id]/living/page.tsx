import { notFound } from "next/navigation";
import { Workspace } from "@/app/workspace";
import { fixtureProjects } from "@/lib/fixtures";
import { projectIdPattern } from "@/lib/workspace";

export const dynamic = "force-dynamic";

export default async function LivingPage({ params, searchParams }: {
  params: Promise<{ id: string }>;
  searchParams: Promise<{ ref?: string }>;
}) {
  const { id } = await params;
  const { ref } = await searchParams;
  if (!projectIdPattern.test(id) || fixtureProjects().length) notFound();
  return <Workspace key={id} projectId={id.toLowerCase()} view="living" initialRef={ref} />;
}
