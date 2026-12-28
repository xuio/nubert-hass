import Foundation
import IOKit

func usbPorts() -> Set<String> {
  var iterator: io_iterator_t = 0
  guard
    IOServiceGetMatchingServices(
      kIOMainPortDefault, IOServiceMatching("IOUSBHostDevice"), &iterator) == KERN_SUCCESS
  else { return [] }
  defer { IOObjectRelease(iterator) }
  var locations = Set<String>()
  while true {
    let device = IOIteratorNext(iterator)
    if device == 0 { break }
    defer { IOObjectRelease(device) }
    func number(_ key: String) -> UInt32? {
      (IORegistryEntryCreateCFProperty(device, key as CFString, kCFAllocatorDefault, 0)?
        .takeRetainedValue() as? NSNumber)?.uint32Value
    }
    if number("idVendor") == 0x0bda, number("idProduct") == 0x4e27, let port = number("locationID")
    {
      locations.insert(String(port, radix: 16))
    }
  }
  return locations
}
