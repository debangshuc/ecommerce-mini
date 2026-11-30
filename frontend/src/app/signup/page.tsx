"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import {
  Check,
  CheckCircle2,
  GraduationCap,
  Mail,
  MailCheck,
  Phone,
  User,
} from "lucide-react";
import { isCollegeEmail } from "@/lib/student";
import { signupSchema, type SignupValues } from "@/lib/validation";
import { cn } from "@/lib/utils";
import { INTERESTS } from "@/data/interests";
import {
  register as registerAccount,
  resendConfirmation,
  sendOtp,
  verifyOtp,
} from "@/services/authService";
import { AuthShell } from "@/components/layout/AuthShell";
import { Button } from "@/components/ui/Button";
import { Input } from "@/components/ui/Input";
import { InterestPicker } from "@/components/ui/InterestPicker";
import { OtpInput } from "@/components/ui/OtpInput";
import { PasswordInput } from "@/components/ui/PasswordInput";

type Step = "details" | "otp" | "interests" | "done";

const STEPS: { id: Step; label: string }[] = [
  { id: "details", label: "Account" },
  { id: "otp", label: "Verify phone" },
  { id: "interests", label: "Interests" },
  { id: "done", label: "Confirm" },
];

const OTP_LENGTH = 6;
const RESEND_SECONDS = 30;
const CONFIRM_RESEND_SECONDS = 60; // backend enforces a ~60s cooldown (FR-24)
const MIN_INTERESTS = 3;

const emptyDigits = (): string[] => Array.from({ length: OTP_LENGTH }, () => "");

function formatTimer(seconds: number): string {
  const mm = Math.floor(seconds / 60);
  const ss = String(seconds % 60).padStart(2, "0");
  return `${mm}:${ss}`;
}

function Stepper({ current }: { current: Step }) {
  const currentIndex = STEPS.findIndex((s) => s.id === current);
  return (
    <ol className="mb-8 flex items-center gap-2" aria-label="Signup progress">
      {STEPS.map((step, index) => {
        const done = index < currentIndex;
        const active = index === currentIndex;
        return (
          <li key={step.id} className="flex flex-1 items-center gap-2">
            <span
              className={cn(
                "grid h-7 w-7 shrink-0 place-items-center rounded-full text-xs font-bold",
                done && "bg-mint-500 text-white",
                active && "bg-lavender-600 text-white",
                !done && !active && "bg-line text-ink-muted"
              )}
            >
              {done ? <Check size={14} strokeWidth={3} /> : index + 1}
            </span>
            <span
              className={cn(
                "hidden text-xs font-semibold sm:block",
                active ? "text-ink" : "text-ink-muted"
              )}
            >
              {step.label}
            </span>
            {index < STEPS.length - 1 && (
              <span className="h-px flex-1 bg-line" aria-hidden="true" />
            )}
          </li>
        );
      })}
    </ol>
  );
}

export default function SignupPage() {
  const router = useRouter();

  const [step, setStep] = useState<Step>("details");
  const [details, setDetails] = useState<SignupValues | null>(null);

  // OTP state
  const [digits, setDigits] = useState<string[]>(emptyDigits());
  const [otpStatus, setOtpStatus] = useState<"idle" | "error" | "success">("idle");
  const [otpMessage, setOtpMessage] = useState("");
  const [otpSending, setOtpSending] = useState(false);
  const [verifying, setVerifying] = useState(false);
  const [secondsLeft, setSecondsLeft] = useState(RESEND_SECONDS);
  const [resendNotice, setResendNotice] = useState(false);
  const [devOtp, setDevOtp] = useState<string | null>(null);
  const [verifyToken, setVerifyToken] = useState<string | null>(null);
  const [phoneRegistered, setPhoneRegistered] = useState(false);

  // Interests + registration state
  const [interests, setInterests] = useState<string[]>([]);
  const [creating, setCreating] = useState(false);
  const [registerError, setRegisterError] = useState("");
  const [registered, setRegistered] = useState(false);
  const [registerMessage, setRegisterMessage] = useState("");
  const [confirmSeconds, setConfirmSeconds] = useState(CONFIRM_RESEND_SECONDS);

  const {
    register,
    handleSubmit,
    watch,
    formState: { errors, isSubmitting },
  } = useForm<SignupValues>({
    resolver: zodResolver(signupSchema),
    defaultValues: {
      fullName: "",
      email: "",
      phone: "",
      password: "",
      confirmPassword: "",
    },
  });

  const password = watch("password") ?? "";
  const emailValue = watch("email") ?? "";
  const looksLikeEmail = /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(emailValue.trim());
  const collegeEmail = looksLikeEmail && isCollegeEmail(emailValue);

  const rules = [
    { label: "At least 8 characters", met: password.length >= 8 },
    { label: "One uppercase letter", met: /[A-Z]/.test(password) },
    { label: "One number", met: /[0-9]/.test(password) },
  ];

  // Resend countdown (OTP step)
  useEffect(() => {
    if (step !== "otp" || secondsLeft <= 0) return;
    const timer = setTimeout(() => setSecondsLeft((s) => s - 1), 1000);
    return () => clearTimeout(timer);
  }, [step, secondsLeft]);

  // Confirm-email resend cooldown (FR-24: the backend enforces ~60s)
  useEffect(() => {
    if (step !== "done" || confirmSeconds <= 0) return;
    const timer = setTimeout(() => setConfirmSeconds((s) => s - 1), 1000);
    return () => clearTimeout(timer);
  }, [step, confirmSeconds]);

  const maskedPhone = details
    ? `+91 ${details.phone.slice(0, 2)}••••••${details.phone.slice(-2)}`
    : "";

  const requestOtp = async (phone: string) => {
    setOtpSending(true);
    setOtpStatus("idle");
    setOtpMessage("");
    setResendNotice(false);
    try {
      const res = await sendOtp(phone);
      setDevOtp(res.devOtp ?? null);
      setDigits(emptyDigits());
      setSecondsLeft(RESEND_SECONDS);
      setPhoneRegistered(false);
      return true;
    } catch (error) {
      const status = error instanceof Error && "status" in error
        ? (error as { status: number }).status
        : 0;
      const message = error instanceof Error ? error.message : "";
      if (status === 409) {
        setPhoneRegistered(true);
        setOtpStatus("error");
        setOtpMessage("This phone number is already registered — try logging in.");
      } else {
        setOtpStatus("error");
        setOtpMessage(message || "Could not send the code. Please try again.");
      }
      return false;
    } finally {
      setOtpSending(false);
    }
  };

  const onDetailsSubmit = async (values: SignupValues) => {
    setDetails(values);
    // Stay on the details step when the OTP can't be sent (e.g. 409 already
    // registered) so the error and the "Log in instead" link render together.
    const sent = await requestOtp(values.phone);
    if (sent) {
      setStep("otp");
    }
  };

  const handleDigitsChange = (next: string[]) => {
    setDigits(next);
    if (otpStatus !== "idle") {
      setOtpStatus("idle");
      setOtpMessage("");
    }
  };

  const handleVerify = async () => {
    if (!details) return;
    if (digits.some((d) => d === "")) {
      setOtpStatus("error");
      setOtpMessage(`Enter all ${OTP_LENGTH} digits of the code.`);
      return;
    }
    setVerifying(true);
    try {
      const res = await verifyOtp(details.phone, digits.join(""));
      setVerifyToken(res.verifyToken);
      setOtpStatus("success");
      setOtpMessage("Phone number verified!");
      setTimeout(() => setStep("interests"), 900);
    } catch (error) {
      const message = error instanceof Error ? error.message : "";
      if (message.toLowerCase().includes("too many attempts")) {
        setOtpStatus("error");
        setOtpMessage("Too many wrong attempts. Please request a new code.");
      } else {
        setOtpStatus("error");
        setOtpMessage(message || "That code is incorrect. Please try again.");
      }
    } finally {
      setVerifying(false);
    }
  };

  const handleResend = async () => {
    if (!details) return;
    setResendNotice(true);
    await requestOtp(details.phone);
  };

  const finish = async (chosen: string[]) => {
    if (!details || !verifyToken) return;
    setCreating(true);
    setRegisterError("");
    try {
      // Interests map to real product-category slugs (deduped) — FR-3.
      const categorySlugs = Array.from(
        new Set(
          INTERESTS.filter((interest) => chosen.includes(interest.id)).flatMap(
            (interest) => interest.categories
          )
        )
      );
      const res = await registerAccount({
        fullName: details.fullName,
        email: details.email,
        password: details.password,
        phone: details.phone,
        verifyToken,
        categorySlugs,
      });
      setRegisterMessage(res.message);
      setRegistered(true);
      setStep("done");
    } catch (error) {
      setRegisterError(
        error instanceof Error ? error.message : "Could not create the account."
      );
    } finally {
      setCreating(false);
    }
  };

  const handleResendConfirmation = async () => {
    if (!details) return;
    setConfirmSeconds(CONFIRM_RESEND_SECONDS);
    try {
      await resendConfirmation(details.email);
      setRegisterMessage(
        `Confirmation email re-sent to ${details.email}. Check your inbox.`
      );
    } catch (error) {
      const message = error instanceof Error ? error.message : "";
      setRegisterMessage(
        message.includes("recently")
          ? "The email was just sent — give it a minute, then check your inbox."
          : message || "Could not re-send the email right now."
      );
    }
  };

  const titles: Record<Step, { title: string; subtitle: string }> = {
    details: {
      title: "Create your account",
      subtitle: "Join CampusCart for student deals and easy ordering.",
    },
    otp: {
      title: "Verify your phone",
      subtitle: `We sent a ${OTP_LENGTH}-digit code to ${maskedPhone}.`,
    },
    interests: {
      title: "What are you into?",
      subtitle:
        "Pick a few interests and we'll tune your feed. You can change them any time in your profile.",
    },
    done: {
      title: "One last step: confirm your email",
      subtitle: registered
        ? registerMessage
        : "We're creating your account…",
    },
  };

  const footer =
    step === "details" ? (
      <>
        Already have an account?{" "}
        <Link href="/login" className="font-semibold text-lavender-700 hover:underline">
          Log in
        </Link>
      </>
    ) : step === "otp" ? (
      <>
        Wrong number?{" "}
        <button
          type="button"
          onClick={() => setStep("details")}
          className="font-semibold text-lavender-700 hover:underline"
        >
          Go back and edit
        </button>
      </>
    ) : step === "interests" ? (
      <>
        <button
          type="button"
          onClick={() => setStep("details")}
          className="font-semibold text-lavender-700 hover:underline"
        >
          Go back and edit details
        </button>
        {" · "}
        <Link href="/login" className="font-semibold text-lavender-700 hover:underline">
          Already have an account? Log in
        </Link>
      </>
    ) : (
      <Link href="/login" className="font-semibold text-lavender-700 hover:underline">
        Go to login
      </Link>
    );

  return (
    <AuthShell
      title={titles[step].title}
      subtitle={titles[step].subtitle}
      footer={footer}
    >
      <Stepper current={step} />

      {/* ---------- Step 1: details ---------- */}
      {step === "details" && (
        <form
          onSubmit={handleSubmit(onDetailsSubmit)}
          noValidate
          className="space-y-5"
        >
          <Input
            label="Full name"
            autoComplete="name"
            placeholder="Aarav Sharma"
            leftIcon={<User size={18} />}
            error={errors.fullName?.message}
            {...register("fullName")}
          />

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
            {!errors.email && collegeEmail && (
              <p className="mt-2 flex items-center gap-2 text-xs font-semibold text-mint-600">
                <GraduationCap size={16} /> College email detected: you&apos;ll
                get student prices.
              </p>
            )}
            {!errors.email && !collegeEmail && (
              <p className="mt-2 text-xs text-ink-muted">
                Tip: use your college email (.edu, .ac.in) to unlock student
                prices. Personal emails see regular prices.
              </p>
            )}
          </div>

          <Input
            label="Phone number"
            type="tel"
            inputMode="numeric"
            autoComplete="tel"
            placeholder="9876543210"
            maxLength={10}
            leftIcon={<Phone size={18} />}
            hint="We'll send a verification code to this number."
            error={errors.phone?.message}
            {...register("phone")}
          />

          <PasswordInput
            label="Password"
            autoComplete="new-password"
            placeholder="Create a password"
            error={errors.password?.message}
            {...register("password")}
          />

          <ul className="space-y-1.5">
            {rules.map((rule) => (
              <li
                key={rule.label}
                className={cn(
                  "flex items-center gap-2 text-xs",
                  rule.met ? "text-mint-600" : "text-ink-muted"
                )}
              >
                <Check size={14} strokeWidth={3} />
                {rule.label}
              </li>
            ))}
          </ul>

          <PasswordInput
            label="Confirm password"
            autoComplete="new-password"
            placeholder="Re-enter your password"
            error={errors.confirmPassword?.message}
            {...register("confirmPassword")}
          />

          <Button type="submit" size="lg" fullWidth loading={isSubmitting || otpSending}>
            Continue
          </Button>

          {otpStatus === "error" && otpMessage && !errors.phone && (
            <div className="rounded-2xl bg-peach-100 px-4 py-3 text-sm text-danger" role="alert">
              {otpMessage}
              {phoneRegistered && (
                <>
                  {" "}
                  <Link href="/login" className="font-semibold underline">
                    Log in instead
                  </Link>
                </>
              )}
            </div>
          )}
        </form>
      )}

      {/* ---------- Step 2: OTP ---------- */}
      {step === "otp" && (
        <div className="space-y-6">
          <OtpInput
            digits={digits}
            onChange={handleDigitsChange}
            status={otpStatus}
            disabled={verifying || otpStatus === "success"}
          />

          <div className="min-h-[1.5rem]" aria-live="polite">
            {otpStatus === "error" && otpMessage && (
              <p role="alert" className="text-sm font-medium text-danger">
                {otpMessage}
              </p>
            )}
            {otpStatus === "success" && (
              <p className="flex items-center gap-2 text-sm font-semibold text-mint-600">
                <CheckCircle2 size={18} /> {otpMessage}
              </p>
            )}
            {otpStatus === "idle" && resendNotice && (
              <p className="text-sm font-medium text-lavender-700">
                A new code has been sent to {maskedPhone}.
              </p>
            )}
          </div>

          <Button
            size="lg"
            fullWidth
            onClick={handleVerify}
            loading={verifying}
            disabled={otpStatus === "success"}
          >
            Verify &amp; continue
          </Button>

          <div className="text-center text-sm text-ink-soft">
            {secondsLeft > 0 ? (
              <p>
                Resend code in{" "}
                <span className="font-bold tabular-nums text-ink">
                  {formatTimer(secondsLeft)}
                </span>
              </p>
            ) : (
              <p>
                Didn&apos;t get it?{" "}
                <button
                  type="button"
                  onClick={handleResend}
                  disabled={otpSending}
                  className="font-semibold text-lavender-700 hover:underline disabled:opacity-50"
                >
                  Resend code
                </button>
              </p>
            )}
          </div>

          {devOtp && (
            <p className="rounded-2xl bg-lavender-50 px-4 py-3 text-xs text-ink-soft">
              Demo only: no SMS is sent. Enter the code{" "}
              <strong className="tracking-widest">{devOtp}</strong> to continue.
            </p>
          )}
        </div>
      )}

      {/* ---------- Step 3: interests ---------- */}
      {step === "interests" && (
        <div className="space-y-6">
          <InterestPicker selected={interests} onChange={setInterests} />

          <p className="text-sm text-ink-soft" aria-live="polite">
            <strong className="text-ink">{interests.length}</strong> selected
            {interests.length < MIN_INTERESTS &&
              ` · pick at least ${MIN_INTERESTS} for the best feed`}
          </p>

          {registerError && (
            <p role="alert" className="rounded-2xl bg-peach-100 px-4 py-3 text-sm text-danger">
              {registerError}
            </p>
          )}

          <Button
            size="lg"
            fullWidth
            loading={creating}
            disabled={interests.length < MIN_INTERESTS}
            onClick={() => finish(interests)}
          >
            Create account
          </Button>
        </div>
      )}

      {/* ---------- Step 4: confirm email ---------- */}
      {step === "done" && registered && (
        <div className="space-y-6 text-center">
          <div className="flex justify-center">
            <span className="grid h-14 w-14 place-items-center rounded-full bg-mint-100 text-mint-600">
              <MailCheck size={28} />
            </span>
          </div>

          <p className="text-sm text-ink-soft">
            We sent a confirmation link to{" "}
            <strong className="text-ink">{details?.email}</strong>. Click it to
            unlock your account — then log in.
          </p>

          {registerMessage && (
            <p className="rounded-2xl bg-lavender-50 px-4 py-3 text-sm text-ink-soft">
              {registerMessage}
            </p>
          )}

          <div className="space-y-3">
            <Link href="/login" className="block">
              <Button size="lg" fullWidth>
                Go to login
              </Button>
            </Link>
            <button
              type="button"
              onClick={handleResendConfirmation}
              disabled={confirmSeconds > 0}
              className="text-sm font-semibold text-lavender-700 hover:underline disabled:opacity-50"
            >
              {confirmSeconds > 0
                ? `Resend email available in ${formatTimer(confirmSeconds)}`
                : "Didn't get it? Resend confirmation email"}
            </button>
          </div>
        </div>
      )}
    </AuthShell>
  );
}
