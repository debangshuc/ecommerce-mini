import Link from "next/link";
import { MailCheck } from "lucide-react";
import { AuthShell } from "@/components/layout/AuthShell";
import { Button } from "@/components/ui/Button";

export default function AuthConfirmedPage() {
  return (
    <AuthShell
      title="Email confirmed"
      subtitle="Your CampusCart account is active — log in to start shopping."
      footer={
        <>
          Need to create another account?{" "}
          <Link href="/signup" className="font-semibold text-lavender-700 hover:underline">
            Sign up
          </Link>
        </>
      }
    >
      <div className="space-y-6 text-center">
        <div className="flex justify-center">
          <span className="grid h-14 w-14 place-items-center rounded-full bg-mint-100 text-mint-600">
            <MailCheck size={28} />
          </span>
        </div>

        <p className="text-sm text-ink-soft">
          Your email has been confirmed. Student prices are unlocked for
          allowlisted college emails.
        </p>

        <Link href="/login">
          <Button size="lg" fullWidth>
            Log in
          </Button>
        </Link>
      </div>
    </AuthShell>
  );
}
