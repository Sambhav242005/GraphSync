import { redirect } from "next/navigation";
import { fixtureProjects } from "@/lib/fixtures";

export const dynamic = "force-dynamic";

export default function Home() {
  const [first] = fixtureProjects();
  redirect(first ? `/projects/${first.project.id}/board` : "/projects");
}
