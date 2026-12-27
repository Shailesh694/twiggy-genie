import { useCallback, useEffect, useState, type FormEvent, type ReactNode } from "react";

import { messageFromError, profileApi } from "../lib/api";
import { dietLabel } from "../lib/format";
import type { Address, Profile } from "../lib/types";
import { useAuth } from "../state/AuthContext";
import { CheckIcon, PinIcon, PlusIcon, TrashIcon } from "./icons";

const DIETS = [
  { value: "veg", label: "Vegetarian" },
  { value: "jain", label: "Jain" },
  { value: "eggetarian", label: "Eggetarian" },
  { value: "nonveg", label: "Non-vegetarian" },
];

export function ProfileView() {
  const { token, user, logout } = useAuth();
  const [profile, setProfile] = useState<Profile | null>(null);
  const [diet, setDiet] = useState("nonveg");
  const [budget, setBudget] = useState("");
  const [allergens, setAllergens] = useState("");
  const [addresses, setAddresses] = useState<Address[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [showAddressForm, setShowAddressForm] = useState(false);

  const loadAll = useCallback(async () => {
    if (!token) return;
    setError(null);
    try {
      const [profileResult, allergenResult, addressResult] = await Promise.all([
        profileApi.get(token),
        profileApi.getAllergens(token),
        profileApi.listAddresses(token),
      ]);
      setProfile(profileResult);
      setDiet(profileResult.diet);
      setBudget(
        profileResult.preferred_budget === null
          ? ""
          : String(profileResult.preferred_budget),
      );
      setAllergens(allergenResult.allergens.join(", "));
      setAddresses(addressResult);
    } catch (err) {
      setError(messageFromError(err));
    }
  }, [token]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const saveProfile = async (event: FormEvent) => {
    event.preventDefault();
    if (!token) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const updated = await profileApi.update(token, {
        diet,
        preferred_budget: budget.trim() === "" ? undefined : Number(budget),
      });
      setProfile(updated);
      setNotice("Profile updated.");
    } catch (err) {
      setError(messageFromError(err));
    } finally {
      setBusy(false);
    }
  };

  const saveAllergens = async (event: FormEvent) => {
    event.preventDefault();
    if (!token) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const codes = allergens
        .split(",")
        .map((code) => code.trim().toLowerCase())
        .filter(Boolean);
      const result = await profileApi.setAllergens(token, codes);
      setAllergens(result.allergens.join(", "));
      setNotice("Allergens updated.");
    } catch (err) {
      setError(messageFromError(err));
    } finally {
      setBusy(false);
    }
  };

  const makeDefault = async (address: Address) => {
    if (!token) return;
    setBusy(true);
    setError(null);
    try {
      await profileApi.setDefaultAddress(token, address.id, address.version);
      await loadAll();
    } catch (err) {
      setError(messageFromError(err));
    } finally {
      setBusy(false);
    }
  };

  const removeAddress = async (address: Address) => {
    if (!token) return;
    setBusy(true);
    setError(null);
    try {
      await profileApi.deleteAddress(token, address.id, address.version);
      await loadAll();
    } catch (err) {
      setError(messageFromError(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="content">
      <div className="view-header">
        <div>
          <h1>Profile</h1>
          <p>{user?.email ?? "Your account"}</p>
        </div>
        <button className="btn ghost small" onClick={logout}>
          Sign out
        </button>
      </div>

      {error && <div className="banner error" style={{ marginBottom: 16 }}>{error}</div>}
      {notice && (
        <div className="banner info" style={{ marginBottom: 16 }}>
          <CheckIcon size={16} />
          <span>{notice}</span>
        </div>
      )}

      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(300px, 1fr))", gap: 20 }}>
        <Card title="Taste profile">
          <form onSubmit={saveProfile}>
            <div className="field">
              <label htmlFor="diet">Dietary preference</label>
              <select
                id="diet"
                className="select"
                value={diet}
                onChange={(event) => setDiet(event.target.value)}
              >
                {DIETS.map((option) => (
                  <option key={option.value} value={option.value}>
                    {option.label}
                  </option>
                ))}
              </select>
            </div>
            <div className="field">
              <label htmlFor="budget">Preferred budget (₹)</label>
              <input
                id="budget"
                className="input"
                type="number"
                min={0}
                value={budget}
                onChange={(event) => setBudget(event.target.value)}
                placeholder="Optional"
              />
            </div>
            <button className="btn primary" type="submit" disabled={busy}>
              Save profile
            </button>
            {profile && (
              <div className="faint" style={{ marginTop: 10 }}>
                Current diet: {dietLabel(profile.diet)}
              </div>
            )}
          </form>
        </Card>

        <Card title="Allergens">
          <form onSubmit={saveAllergens}>
            <div className="field">
              <label htmlFor="allergens">Allergen codes (comma separated)</label>
              <input
                id="allergens"
                className="input"
                value={allergens}
                onChange={(event) => setAllergens(event.target.value)}
                placeholder="peanut, dairy, gluten"
              />
            </div>
            <button className="btn primary" type="submit" disabled={busy}>
              Save allergens
            </button>
            <p className="faint" style={{ marginTop: 8 }}>
              Genie warns you before adding dishes that declare a conflict.
            </p>
          </form>
        </Card>

        <Card title="Delivery addresses">
          <div className="stack" style={{ gap: 10 }}>
            {addresses.length === 0 ? (
              <div className="faint">No saved addresses.</div>
            ) : (
              addresses.map((address) => (
                <div
                  key={address.id}
                  style={{
                    border: "1px solid var(--border)",
                    borderRadius: "var(--radius-md)",
                    padding: 12,
                  }}
                >
                  <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
                    <PinIcon size={15} />
                    <strong style={{ fontSize: 14 }}>{address.label}</strong>
                    {address.is_default && <span className="badge sage">Default</span>}
                  </div>
                  <div className="faint" style={{ marginTop: 4 }}>
                    {address.address_line1}
                    {address.locality ? `, ${address.locality}` : ""}, {address.city}
                  </div>
                  <div style={{ display: "flex", gap: 8, marginTop: 8 }}>
                    {!address.is_default && (
                      <button
                        className="btn subtle small"
                        onClick={() => void makeDefault(address)}
                        disabled={busy}
                      >
                        Make default
                      </button>
                    )}
                    <button
                      className="btn subtle small"
                      onClick={() => void removeAddress(address)}
                      disabled={busy}
                      aria-label={`Remove ${address.label}`}
                    >
                      <TrashIcon size={14} /> Remove
                    </button>
                  </div>
                </div>
              ))
            )}

            {showAddressForm ? (
              <AddressForm
                onCreated={() => {
                  setShowAddressForm(false);
                  void loadAll();
                }}
                onCancel={() => setShowAddressForm(false)}
                onError={setError}
              />
            ) : (
              <button
                className="btn ghost small"
                onClick={() => setShowAddressForm(true)}
              >
                <PlusIcon size={15} /> Add address
              </button>
            )}
          </div>
        </Card>
      </div>
    </div>
  );
}

function Card({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section
      style={{
        border: "1px solid var(--border)",
        borderRadius: "var(--radius-lg)",
        background: "var(--surface)",
        padding: 20,
      }}
    >
      <h3 style={{ fontSize: 16, marginBottom: 14 }}>{title}</h3>
      {children}
    </section>
  );
}

function AddressForm({
  onCreated,
  onCancel,
  onError,
}: {
  onCreated: () => void;
  onCancel: () => void;
  onError: (message: string) => void;
}) {
  const { token } = useAuth();
  const [label, setLabel] = useState("Home");
  const [line1, setLine1] = useState("");
  const [locality, setLocality] = useState("");
  const [city, setCity] = useState("");
  const [lat, setLat] = useState("");
  const [lng, setLng] = useState("");
  const [busy, setBusy] = useState(false);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!token) return;
    setBusy(true);
    try {
      await profileApi.createAddress(token, {
        label,
        address_line1: line1,
        locality: locality || null,
        city,
        lat: Number(lat),
        lng: Number(lng),
        country: "India",
      });
      onCreated();
    } catch (err) {
      onError(messageFromError(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <form
      onSubmit={submit}
      style={{
        border: "1px solid var(--border-strong)",
        borderRadius: "var(--radius-md)",
        padding: 14,
      }}
    >
      <div className="field">
        <label htmlFor="addr-label">Label</label>
        <input
          id="addr-label"
          className="input"
          value={label}
          onChange={(event) => setLabel(event.target.value)}
          required
        />
      </div>
      <div className="field">
        <label htmlFor="addr-line1">Address</label>
        <input
          id="addr-line1"
          className="input"
          value={line1}
          onChange={(event) => setLine1(event.target.value)}
          required
        />
      </div>
      <div className="row">
        <div className="field">
          <label htmlFor="addr-locality">Locality</label>
          <input
            id="addr-locality"
            className="input"
            value={locality}
            onChange={(event) => setLocality(event.target.value)}
          />
        </div>
        <div className="field">
          <label htmlFor="addr-city">City</label>
          <input
            id="addr-city"
            className="input"
            value={city}
            onChange={(event) => setCity(event.target.value)}
            required
          />
        </div>
      </div>
      <div className="row">
        <div className="field">
          <label htmlFor="addr-lat">Latitude</label>
          <input
            id="addr-lat"
            className="input"
            type="number"
            step="any"
            min={-90}
            max={90}
            value={lat}
            onChange={(event) => setLat(event.target.value)}
            required
          />
        </div>
        <div className="field">
          <label htmlFor="addr-lng">Longitude</label>
          <input
            id="addr-lng"
            className="input"
            type="number"
            step="any"
            min={-180}
            max={180}
            value={lng}
            onChange={(event) => setLng(event.target.value)}
            required
          />
        </div>
      </div>
      <div style={{ display: "flex", gap: 8 }}>
        <button className="btn primary small" type="submit" disabled={busy}>
          Save address
        </button>
        <button className="btn subtle small" type="button" onClick={onCancel}>
          Cancel
        </button>
      </div>
    </form>
  );
}
