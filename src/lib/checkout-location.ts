import type { DetectedAddress } from "@/lib/api"

export interface CheckoutAddressFields {
  address_line1: string
  address_line2: string
  landmark: string
  locality: string
  city: string
  district: string
  state: string
  pincode: string
}

export class CurrentLocationError extends Error {
  constructor(message: string) {
    super(message)
    this.name = "CurrentLocationError"
  }
}

export interface CurrentCoordinates {
  latitude: number
  longitude: number
  accuracy: number
}

// This triggers a customer choice, never a rejection of valid coordinates.
export const LOCATION_ACCURACY_WARNING_METRES = 100

export class ApproximateLocationError extends CurrentLocationError {
  coordinates: CurrentCoordinates
  constructor(coordinates: CurrentCoordinates) {
    super(`Your location is approximately ${Math.ceil(coordinates.accuracy)} metres accurate. You can use this approximate location to find an address, or enter your delivery address manually.`)
    this.coordinates = coordinates
  }
}

export function getCurrentCoordinates(
  geolocation: Pick<Geolocation, "getCurrentPosition">,
): Promise<CurrentCoordinates> {
  return new Promise((resolve, reject) => {
    geolocation.getCurrentPosition(
      ({ coords }) => {
        const { latitude, longitude, accuracy } = coords
        if (!Number.isFinite(latitude) || Math.abs(latitude) > 90
          || !Number.isFinite(longitude) || Math.abs(longitude) > 180
          || !Number.isFinite(accuracy) || accuracy < 0) {
          reject(new CurrentLocationError("Your location accuracy is unavailable. Please try again, or enter your address manually."))
        } else {
          resolve({ latitude, longitude, accuracy })
        }
      },
      (error) => {
        if (error.code === error.PERMISSION_DENIED) {
          reject(new CurrentLocationError("Location permission was denied. Allow location in your browser's site permissions and your device's Location settings, or enter your address manually."))
        } else if (error.code === error.TIMEOUT) {
          reject(new CurrentLocationError("The location request timed out. Please try again, or enter your address manually."))
        } else {
          reject(new CurrentLocationError("Your location is unavailable. Please try again, or enter your address manually."))
        }
      },
      { enableHighAccuracy: true, timeout: 20000, maximumAge: 0 },
    )
  })
}

export async function detectAddressFromCurrentLocation(
  geolocation: Pick<Geolocation, "getCurrentPosition">,
  reverseGeocode: (latitude: number, longitude: number) => Promise<DetectedAddress>,
): Promise<DetectedAddress> {
  const coordinates = await getCurrentCoordinates(geolocation)
  if (coordinates.accuracy > LOCATION_ACCURACY_WARNING_METRES) throw new ApproximateLocationError(coordinates)
  return addressFromCoordinates(coordinates, reverseGeocode)
}

export async function addressFromCoordinates(
  coordinates: CurrentCoordinates,
  reverseGeocode: (latitude: number, longitude: number) => Promise<DetectedAddress>,
): Promise<DetectedAddress> {
  const detected = await reverseGeocode(coordinates.latitude, coordinates.longitude)
  assertDetectedAddressDetails(detected)
  return detected
}

export function assertDetectedAddressDetails(detected: DetectedAddress | null | undefined): asserts detected is DetectedAddress {
  if (!detected || ![detected.address_line1, detected.locality, detected.city, detected.district, detected.state, detected.pincode].some((value) => value?.trim())) {
    throw new CurrentLocationError("No address details were found at your location. Please enter your address manually.")
  }
}

export function mergeDetectedAddress(
  current: CheckoutAddressFields,
  detected: DetectedAddress,
  protectedFields: ReadonlySet<keyof CheckoutAddressFields> = new Set(),
): CheckoutAddressFields {
  const keys: (keyof CheckoutAddressFields)[] = [
    "address_line1",
    "address_line2",
    "landmark",
    "locality",
    "city",
    "district",
    "state",
    "pincode",
  ]
  return keys.reduce((result, key) => {
    let value = detected[key]?.trim().replace(/\s+/g, " ")
    if (key === "pincode") value = value?.match(/\b[1-9]\d{5}\b/)?.[0] ?? ""
    if (key === "district") value = value?.replace(/\s+district$/i, "")
    if (value && !current[key].trim() && !protectedFields.has(key)) result[key] = value
    return result
  }, { ...current })
}
