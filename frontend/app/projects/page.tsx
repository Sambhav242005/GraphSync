import { Workspace } from "@/app/workspace";
import { fixtureProjects } from "@/lib/fixtures";

export const dynamic = "force-dynamic";

export default function ProjectsPage() {
  return <Workspace projects={fixtureProjects()} />;
}
