# Automatically resizes the given filesystem.
class Tasks::AutoResize < Task
  attr_reader :device

  def initialize(device, type: )
    @device = device
    @type = type
    add_dependency(:Devices, @device)
    add_dependency(:Mount, "/sys")
    # For better user experience.
    # Otherwise the device may look like it's hanging.
    add_dependency(:Target, :Graphics)
  end

  # Computes whether a filesystem needs to be expanded.
  # This way the long-running tasks happen only once.
  # TODO: parse more than ext filesystems
  def needs_resize?()
    # Parse the output of dumpe2fs
    data = `dumpe2fs -h #{@device.shellescape}`
      .lines
      .map(&:strip)
      .map { |line| line.split(/:\s*/, 2) }
      .select { |pair| pair.length == 2 }
      .to_h

    block_size = data["Block size"].to_f
    block_count = data["Block count"].to_f

    # In bytes
    filesystem_size = block_count * block_size

    device_file = File.realpath(@device)
    sys_file = Dir.glob("/sys/block/*/#{device_file.split("/").last}").first

    # In bytes. From 512 bytes sectors.
    partition_size = 512 * File.read(File.join(sys_file, "size")).to_f

    # Leave 32 MiB fudge so a 16 MiB margin for Android crypto-footer /
    # recovery compatibility does not trigger repeated resizes.
    fudge = 32 * 1024 * 1024

    # Output the sizes in the log, for later interpretations.
    log("#{@device}: #{filesystem_size}/#{partition_size} in use.")

    # Resize when the filesystem size is smaller than the available space.
    # (While accounting for some fudge.)
    filesystem_size < (partition_size - fudge)
  end

  def target_block_count()
    data = `dumpe2fs -h #{@device.shellescape}`
      .lines
      .map(&:strip)
      .map { |line| line.split(/:\s*/, 2) }
      .select { |pair| pair.length == 2 }
      .to_h

    block_size = data["Block size"].to_i
    device_file = File.realpath(@device)
    sys_file = Dir.glob("/sys/block/*/#{device_file.split("/").last}").first
    partition_size = 512 * File.read(File.join(sys_file, "size")).to_i

    # Leave 16 MiB at the end of the partition (e.g. Android userdata crypto footer)
    ((partition_size - 16 * 1024 * 1024) / block_size).to_i
  end

  def run()
    if @type.match(/^ext[234]$/)
      Progress.exec_with_message("Checking #{@device}...") do
        begin
          System.run_long_running("e2fsck", "-p", @device)
        rescue System::CommandError
          $logger.info("e2fsck -p returned non-zero, running e2fsck -fy...")
          begin
            System.run_long_running("e2fsck", "-fy", @device)
          rescue System::CommandError => e
            # e2fsck exits with 1/2 when it fixed errors; do not abort boot
            $logger.warn("e2fsck -fy exited non-zero (#{e.message}), continuing mount...")
          end
        end
      end

      if needs_resize?
        log("Resizing #{@device}...")
        Progress.exec_with_message("Resizing #{@device}...") do
          System.run_long_running("resize2fs", "-f", @device, target_block_count.to_s)
        end
      else
        log("No need to resize #{@device}...")
      end
    else
      $logger.warn("Cannot resize #{@type}... filesystem left untouched.")
    end
  end
end
