"use client";

import Link from "next/link";
import { useState } from "react";
import { useRouter } from "next/navigation";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { GraduationCap, Mail } from "lucide-react";
import { useAuth } from "@/context/AuthContext";
import { isCollegeEmail } from "@/lib/student";
import { loginSchema, type LoginValues } from "@/lib/validation";
import {
  resendConfirmation,
} from "@/services/authService";
import { AuthShell } from "@/components/layout/AuthShell";
import { Button } from "@/components/ui/Button";
import { Input } from "@/components/ui/Input";
import { PasswordInput } from "@/components/ui/PasswordInput";

export default function LoginPage() {
  const router = useRouter();
  const { login } = useAuth();
  const [formError, setFormError] = useState<string | null>(null);
  const [showForgotNotice, setShowForgotNotice] = useState(false);
  const [resendState, setResendState] = useState<"idle" | "sending" | "sent">("idle");
  const [unconfirmedEmail, setUnconfirmedEmail] = useState<string | null>(null);

  const {
    register,
    handleSubmit,
    watch,
    formState: { errors, isSubmitting },
  } = useForm<LoginValues>({
    resolver: zodResolver(loginSchema),
    defaultValues: { email: "", password: "", remember: true },
  });

  const emailValue = watch("email") ?? "";
  const looksLikeEmail = /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(emailValue.trim());
  const collegeEmail = looksLikeEmail && isCollegeEmail(emailValue);

  const onSubmit = async (values: LoginValues) => {
    setFormError(null);
    setUnconfirmedEmail(null);
    const result = await login(values.email, values.password, values.remember);
    if (!result.ok) {
      setFormError(result.error ?? "Could not log in. Please try again.");
      // FR-4: an unconfirmed account can self-recover via a fresh confirmation
      // email (specs/07 item 10) — the emailed link may have expired or been
      // consumed by an inbox scanner.
      if (
        result.error &&
        result.error.toLowerCase().includes("confirm your email")
      ) {
        setUnconfirmedEmail(values.email.trim().toLowerCase());
      }
      return;
    }
    router.push("/");
  };

  const handleResendConfirmation = async () => {
    if (!unconfirmedEmail) return;
    setResendState("sending");
    try {
      await resendConfirmation(unconfirmedEmail);
      setResendState("sent");
      setFormError(null);
    } catch (error) {
      const message = error instanceof Error ? error.message : "";
      setResendState("idle");
      setFormError(
        message.toLowerCase().includes("recently")
          ? "The email was just sent — give it a minute, then check your inbox."
          : message || "Could not re-send the email right now."
      );
    }
  };

  return (
    <AuthShell
      title="Welcome back"
      subtitle="Log in to track orders and checkout faster."
      footer={
        <>
          New to CampusCart?{" "}
          <Link href="/signup" className="font-semibold text-lavender-700 hover:underline">
            Create an account
          </Link>
        </>
      }
    >
      <form onSubmit={handleSubmit(onSubmit)} noValidate className="space-y-5">
        <div>
          <Input
            label="Email"
            type="email"
            autoComplete="email"
            placeholder="you@college.edu"
            leftIcon={<Mail size={18} />}
            error={errors.email?.message}
            {...register("email")}
          />
          {collegeEmail && !errors.email && (
            <p className="mt-2 flex items-center gap-2 text-xs font-semibold text-mint-600">
              <GraduationCap size={16} /> College email detected: student prices
              will be unlocked.
            </p>
          )}
        </div>

        <PasswordInput
          label="Password"
          autoComplete="current-password"
          placeholder="Enter your password"
          error={errors.password?.message}
          {...register("password")}
        />

        <div className="flex items-center justify-between gap-3">
          <label className="flex cursor-pointer items-center gap-2 text-sm text-ink-soft">
            <input
              type="checkbox"
              className="h-4 w-4 rounded border-line accent-lavender-600"
              {...register("remember")}
            />
            Remember me
          </label>
          <button
            type="button"
            onClick={() => setShowForgotNotice(true)}
            className="text-sm font-semibold text-lavender-700 hover:underline"
          >
            Forgot password?
          </button>
        </div>

        {showForgotNotice && (
          <p className="rounded-2xl bg-sky-100 px-4 py-3 text-sm text-ink-soft">
            Password reset isn&apos;t available in this demo — use one of the
            demo accounts below.
          </p>
        )}
        {formError && (
          <p role="alert" className="rounded-2xl bg-peach-100 px-4 py-3 text-sm text-danger">
            {formError}
          </p>
        )}
        {unconfirmedEmail && formError && (
          <div className="space-y-2">
            <Button
              type="button"
              variant="secondary"
              fullWidth
              loading={resendState === "sending"}
              onClick={handleResendConfirmation}
            >
              {resendState === "sent"
                ? "Confirmation email sent — check your inbox"
                : "Resend confirmation email"}
            </Button>
            {resendState === "sent" && (
              <p className="text-xs font-semibold text-mint-600">
                Sent to {unconfirmedEmail}. The link works once — open it in
                this browser.
              </p>
            )}
          </div>
        )}

        <Button type="submit" size="lg" fullWidth loading={isSubmitting}>
          Log in
        </Button>
      </form>

      <p className="mt-6 rounded-2xl bg-lavender-50 px-4 py-3 text-xs text-ink-soft">
        Demo accounts: <strong>aarav.sharma@iitp.ac.in</strong> /{" "}
        <strong>Password1</strong> for student prices,{" "}
        <strong>priya.patel@gmail.com</strong> / <strong>Password1</strong> for
        regular prices.
      </p>
    </AuthShell>
  );
}